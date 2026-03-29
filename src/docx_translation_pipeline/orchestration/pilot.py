from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Sequence

from ..core.enums import PartRole, StageName
from ..exceptions import PipelineError
from ..models import PilotSelection, PilotStageStatus, PilotSummaryReport, SegmentOutcomeReport, TranslationContextBundle
from ..models import TranslationRequest
from ..package import DocxExportService, PackageLoader, PartDiscoveryService
from ..providers import build_provider, build_translation_request_from_bundle
from ..qa import PipelineQAValidator
from ..storage import make_run_id, stage_directory, write_json, write_jsonl
from ..text import (
    CandidateNodeExtractor,
    ContextBuilderService,
    ReinsertionService,
    ReviewRetryService,
    SegmentationService,
    TerminologyResourceLoader,
    build_segment_outcome_report,
    write_problematic_segments_csv,
)
from ..models import load_pipeline_config


PILOT_ALLOWED_TO_STAGES = {
    StageName.EXTRACT_CONTENT,
    StageName.SEGMENT_PROTECT,
    StageName.BUILD_CONTEXT,
    StageName.TRANSLATE,
    StageName.REINSERT,
    StageName.VALIDATE,
    StageName.EXPORT,
}

PILOT_STAGE_ORDER = {
    StageName.EXTRACT_CONTENT: 3,
    StageName.SEGMENT_PROTECT: 4,
    StageName.BUILD_CONTEXT: 5,
    StageName.TRANSLATE: 6,
    StageName.REINSERT: 7,
    StageName.VALIDATE: 8,
    StageName.EXPORT: 9,
}


def run_pilot(
    *,
    config_path: Path,
    pilot_id: str | None = None,
    selected_part_names: Sequence[str] = (),
    selected_part_roles: Sequence[PartRole] = (),
    selected_segment_ids: Sequence[str] = (),
    segment_offset: int = 0,
    segment_limit: int | None = None,
    dry_run: bool = False,
    to_stage: StageName = StageName.EXPORT,
) -> PilotSummaryReport:
    if to_stage not in PILOT_ALLOWED_TO_STAGES:
        raise PipelineError(f"Pilot mode does not support to_stage={to_stage.value}.")
    if segment_offset < 0:
        raise PipelineError("segment_offset must be zero or greater.")
    if segment_limit is not None and segment_limit <= 0:
        raise PipelineError("segment_limit must be greater than zero when provided.")
    if to_stage == StageName.EXTRACT_CONTENT and (selected_segment_ids or segment_offset or segment_limit is not None):
        raise PipelineError("Segment filters require at least to_stage=segment_protect in pilot mode.")

    config = load_pipeline_config(config_path)
    if dry_run and not config.provider.dry_run:
        config = config.model_copy(
            update={"provider": config.provider.model_copy(update={"dry_run": True})}
        )

    resolved_pilot_id = pilot_id or make_run_id().replace("run-", "pilot-", 1)
    pilot_work_dir = (config.paths.working_dir / "pilots" / resolved_pilot_id).resolve()
    pilot_output_dir = (config.paths.output_dir / "pilots" / resolved_pilot_id).resolve()
    artifacts_root = pilot_work_dir / "artifacts"
    pilot_work_dir.mkdir(parents=True, exist_ok=True)
    pilot_output_dir.mkdir(parents=True, exist_ok=True)

    selection = PilotSelection(
        pilot_id=resolved_pilot_id,
        source_docx=config.paths.source_docx,
        selected_part_names=list(selected_part_names),
        selected_part_roles=[role.value for role in selected_part_roles],
        selected_segment_ids=list(selected_segment_ids),
        segment_offset=segment_offset,
        segment_limit=segment_limit,
        dry_run=config.provider.dry_run,
    )
    write_json(
        pilot_work_dir / "pilot_config.snapshot.json",
        {
            "config": config.snapshot(),
            "selection": selection,
        },
    )

    package = PackageLoader().open(config.paths.source_docx)
    parts = PartDiscoveryService().relevant_parts(package)
    scoped_parts = _filter_parts(
        parts=parts,
        selected_part_names=selected_part_names,
        selected_part_roles=selected_part_roles,
    )
    if not scoped_parts:
        raise PipelineError("No relevant OOXML parts remain after the requested pilot part filters.")

    _write_package_artifacts(
        artifacts_root=artifacts_root,
        package=package,
        selected_parts=scoped_parts,
        selection=selection,
    )

    extraction = CandidateNodeExtractor().extract(package=package, parts=scoped_parts)
    extract_dir = stage_directory(artifacts_root, 3, StageName.EXTRACT_CONTENT)
    write_jsonl(extract_dir / "candidate_nodes.jsonl", extraction.items)
    write_json(extract_dir / "summary.json", extraction.summary)

    segment_summary = None
    selected_items = list(extraction.items)
    selected_segments = []
    selected_tokens = []
    context_bundle = None
    translation_execution = None
    reinsertion_execution = None
    qa_execution = None
    export_execution = None

    if PILOT_STAGE_ORDER[to_stage] >= PILOT_STAGE_ORDER[StageName.SEGMENT_PROTECT]:
        segmentation = SegmentationService().segment(
            package=package,
            items=extraction.items,
            extraction_summary=extraction.summary,
        )
        selected_segments = _filter_segments(
            segments=segmentation.segments,
            selected_segment_ids=selected_segment_ids,
            segment_offset=segment_offset,
            segment_limit=segment_limit,
        )
        if not selected_segments:
            raise PipelineError("No logical segments remain after the requested pilot segment filters.")

        selected_item_ids = {
            item_id
            for segment in selected_segments
            for item_id in segment.source_item_ids
        }
        selected_items = [item for item in extraction.items if item.item_id in selected_item_ids]
        selected_token_ids = {
            token_id
            for segment in selected_segments
            for token_id in segment.token_ids
        }
        selected_tokens = [token for token in segmentation.tokens if token.token_id in selected_token_ids]
        segment_summary = _filtered_segmentation_summary(selected_segments)

        segment_dir = stage_directory(artifacts_root, 4, StageName.SEGMENT_PROTECT)
        write_jsonl(segment_dir / "segments.jsonl", selected_segments)
        write_jsonl(segment_dir / "tokens.jsonl", selected_tokens)
        write_json(segment_dir / "summary.json", segment_summary)

    if PILOT_STAGE_ORDER[to_stage] >= PILOT_STAGE_ORDER[StageName.BUILD_CONTEXT]:
        resources = TerminologyResourceLoader().load(
            glossary_files=config.terminology.all_glossary_files(),
            protected_pattern_files=config.protection.all_pattern_files(),
            protected_term_files=config.protection.all_protected_term_files(),
            abbreviation_files=config.terminology.all_abbreviation_files(),
            translation_note_files=config.terminology.all_translation_note_files(),
        )
        built_contexts = ContextBuilderService().build(
            segments=selected_segments,
            resources=resources,
            source_language=config.project.source_language,
            target_language=config.project.target_language,
        )
        context_bundle = TranslationContextBundle(
            source_language=config.project.source_language,
            target_language=config.project.target_language,
            items=list(built_contexts.items),
            summary=built_contexts.summary,
            resources=built_contexts.resources,
            metadata={
                "pilot_id": resolved_pilot_id,
                "doc_id": package.doc_id,
                "source_docx": str(package.source_path),
                "selected_part_names": [part.part_name for part in scoped_parts],
                "global_translation_notes": list(built_contexts.resources.translation_notes),
            },
        )
        context_dir = stage_directory(artifacts_root, 5, StageName.BUILD_CONTEXT)
        write_jsonl(context_dir / "contexts.jsonl", context_bundle.items)
        write_json(context_dir / "summary.json", context_bundle.summary)
        write_json(context_dir / "resources.json", context_bundle.resources)

    if PILOT_STAGE_ORDER[to_stage] >= PILOT_STAGE_ORDER[StageName.TRANSLATE]:
        assert context_bundle is not None
        request = build_translation_request_from_bundle(context_bundle, provider_config=config.provider)
        translation_execution = build_provider(config.provider).translate(
            request,
            provider_config=config.provider,
        )
        translate_dir = stage_directory(artifacts_root, 6, StageName.TRANSLATE)
        write_json(translate_dir / "request.json", translation_execution.request)
        write_jsonl(translate_dir / "prompts.jsonl", translation_execution.prompts)
        write_jsonl(translate_dir / "attempts.jsonl", translation_execution.attempts)
        write_json(translate_dir / "result.json", translation_execution.result)
        write_json(translate_dir / "summary.json", translation_execution.result.summary)

    if PILOT_STAGE_ORDER[to_stage] >= PILOT_STAGE_ORDER[StageName.REINSERT]:
        assert translation_execution is not None
        reinsert_dir = stage_directory(artifacts_root, 7, StageName.REINSERT)
        rebuilt_docx = reinsert_dir / "translated_package.docx"
        reinsertion_service = ReinsertionService(
            unsafe_disable_review_filters=config.reinsert.unsafe_disable_review_filters,
            unsafe_allow_non_translatable_replacement=config.reinsert.unsafe_allow_non_translatable_replacement,
            unsafe_allow_mixed_formatting_replacement=config.reinsert.unsafe_allow_mixed_formatting_replacement,
            unsafe_ignore_reported_token_mismatch=config.reinsert.unsafe_ignore_reported_token_mismatch,
        )
        reinsertion_execution = reinsertion_service.reinsert(
            package=package,
            segments=selected_segments,
            extraction_items=selected_items,
            translation_result=translation_execution.result,
            output_docx=rebuilt_docx,
        )
        enriched_report, outcome_report = build_segment_outcome_report(
            segments=selected_segments,
            translation_result=translation_execution.result,
            reinsertion_report=reinsertion_execution.report,
            translation_request=TranslationRequest.model_validate(translation_execution.request.model_dump(mode="json")),
        )
        retry_pass = ReviewRetryService(reinsertion_service=reinsertion_service).retry_retriable_segments(
            package=package,
            segments=selected_segments,
            extraction_items=selected_items,
            provider_config=config.provider,
            translation_request=TranslationRequest.model_validate(translation_execution.request.model_dump(mode="json")),
            translation_result=translation_execution.result,
            reinsertion_report=enriched_report,
            outcome_report=outcome_report,
            output_docx=rebuilt_docx,
        )
        if retry_pass is not None:
            reinsertion_execution = retry_pass.reinsertion_execution
            outcome_report = retry_pass.outcome_report
        write_jsonl(reinsert_dir / "segment_actions.jsonl", reinsertion_execution.report.segments)
        write_jsonl(
            reinsert_dir / "attention_segments.jsonl",
            [
                record
                for record in reinsertion_execution.report.segments
                if record.status.value != "reinserted"
            ],
        )
        write_json(reinsert_dir / "segment_outcomes.json", outcome_report)
        write_problematic_segments_csv(report=outcome_report, path=reinsert_dir / "segment_review_table.csv")
        if retry_pass is not None:
            write_jsonl(reinsert_dir / "retry_attempts.jsonl", retry_pass.retry_report.attempts)
            write_json(reinsert_dir / "retry_report.json", retry_pass.retry_report)
        write_json(reinsert_dir / "report.json", reinsertion_execution.report)

    if PILOT_STAGE_ORDER[to_stage] >= PILOT_STAGE_ORDER[StageName.VALIDATE]:
        assert translation_execution is not None
        assert reinsertion_execution is not None
        terminology_resources = TerminologyResourceLoader().load(
            glossary_files=config.terminology.all_glossary_files(),
            protected_pattern_files=config.protection.all_pattern_files(),
            protected_term_files=config.protection.all_protected_term_files(),
            abbreviation_files=config.terminology.all_abbreviation_files(),
            translation_note_files=config.terminology.all_translation_note_files(),
        )
        qa_execution = PipelineQAValidator().validate(
            source_package=package,
            extraction_items=selected_items,
            segments=selected_segments,
            translation_result=translation_execution.result,
            translated_docx=reinsertion_execution.output_docx,
            terminology_resources=terminology_resources,
            reinsertion_report=reinsertion_execution.report,
            source_language=config.project.source_language,
            target_language=config.project.target_language,
        )
        validate_dir = stage_directory(artifacts_root, 8, StageName.VALIDATE)
        write_json(validate_dir / "qa_report.json", qa_execution.report)
        write_jsonl(validate_dir / "issues.jsonl", qa_execution.report.issues)
        (validate_dir / "summary.txt").parent.mkdir(parents=True, exist_ok=True)
        (validate_dir / "summary.txt").write_text(qa_execution.summary_text, encoding="utf-8")

    if to_stage == StageName.EXPORT:
        assert reinsertion_execution is not None
        assert qa_execution is not None
        final_docx = pilot_output_dir / f"{config.paths.source_docx.stem}.{config.project.target_language}.pilot.docx"
        export_execution = DocxExportService().export(
            rebuilt_docx=reinsertion_execution.output_docx,
            output_docx=final_docx,
            reinsertion_report=reinsertion_execution.report,
            qa_report=qa_execution.report,
            source_docx=config.paths.source_docx,
            source_entry_count=package.entry_count,
        )
        export_dir = stage_directory(artifacts_root, 9, StageName.EXPORT)
        write_json(export_dir / "export_report.json", export_execution.report)

    summary = _build_pilot_summary(
        pilot_id=resolved_pilot_id,
        selection=selection,
        doc_id=package.doc_id,
        working_dir=pilot_work_dir,
        output_dir=pilot_output_dir,
        extraction_item_count=len(selected_items),
        segment_count=len(selected_segments),
        translation_execution=translation_execution,
        reinsertion_execution=reinsertion_execution,
        qa_execution=qa_execution,
        export_execution=export_execution,
        artifacts_root=artifacts_root,
    )
    write_json(pilot_work_dir / "pilot_summary.json", summary)
    (pilot_work_dir / "pilot_review_checklist.txt").write_text(
        _pilot_review_checklist(summary),
        encoding="utf-8",
    )
    return summary


def _filter_parts(
    *,
    parts,
    selected_part_names: Sequence[str],
    selected_part_roles: Sequence[PartRole],
):
    if not selected_part_names and not selected_part_roles:
        return list(parts)
    allowed_names = {name.lstrip("/") for name in selected_part_names}
    allowed_roles = set(selected_part_roles)
    filtered = []
    for part in parts:
        if allowed_names and part.part_name not in allowed_names:
            continue
        if allowed_roles and part.role not in allowed_roles:
            continue
        filtered.append(part)
    return filtered


def _filter_segments(
    *,
    segments,
    selected_segment_ids: Sequence[str],
    segment_offset: int,
    segment_limit: int | None,
):
    filtered = list(segments)
    if selected_segment_ids:
        allowed_ids = set(selected_segment_ids)
        filtered = [segment for segment in filtered if segment.segment_id in allowed_ids]
    if segment_offset:
        filtered = filtered[segment_offset:]
    if segment_limit is not None:
        filtered = filtered[:segment_limit]
    return filtered


def _filtered_segmentation_summary(segments) -> dict[str, object]:
    support_counts = Counter(segment.support_level.value for segment in segments)
    support_reason_counts = Counter(
        reason
        for segment in segments
        for reason in segment.support_reasons
    )
    token_counts = Counter(
        token.kind.value
        for segment in segments
        for token in segment.tokens
    )
    review_segment_ids = [segment.segment_id for segment in segments if segment.requires_review]
    return {
        "logical_segment_count": len(segments),
        "token_count": sum(len(segment.tokens) for segment in segments),
        "token_counts_by_type": dict(sorted(token_counts.items())),
        "review_segment_count": len(review_segment_ids),
        "review_segment_ids": review_segment_ids,
        "non_translatable_segment_count": sum(1 for segment in segments if not segment.is_translatable),
        "support_counts_by_level": dict(sorted(support_counts.items())),
        "support_reason_counts": dict(sorted(support_reason_counts.items())),
        "notes": [
            "This segmentation summary reflects the pilot-selected subset only.",
        ],
    }


def _write_package_artifacts(
    *,
    artifacts_root: Path,
    package,
    selected_parts,
    selection: PilotSelection,
) -> None:
    load_dir = stage_directory(artifacts_root, 1, StageName.LOAD_PACKAGE)
    discover_dir = stage_directory(artifacts_root, 2, StageName.DISCOVER_PARTS)
    write_json(
        load_dir / "package_inspect.json",
        {
            "package": package.inspect_summary(),
            "selection": selection,
        },
    )
    write_jsonl(discover_dir / "parts.jsonl", selected_parts)
    write_json(
        discover_dir / "summary.json",
        {
            "selected_part_count": len(selected_parts),
            "selected_part_names": [part.part_name for part in selected_parts],
            "selected_part_roles": sorted({part.role.value for part in selected_parts}),
        },
    )


def _build_pilot_summary(
    *,
    pilot_id: str,
    selection: PilotSelection,
    doc_id: str,
    working_dir: Path,
    output_dir: Path,
    extraction_item_count: int,
    segment_count: int,
    translation_execution,
    reinsertion_execution,
    qa_execution,
    export_execution,
    artifacts_root: Path,
) -> PilotSummaryReport:
    translated_segment_count = 0
    skipped_segment_count = 0
    problematic_segment_count = 0
    initial_problematic_count = 0
    recovered_after_retry_count = 0
    unresolved_after_retry_count = 0
    partial_support_segment_count = 0
    unsupported_segment_count = 0
    segment_outcome_counts: dict[str, int] = {}
    segment_reason_code_counts: dict[str, int] = {}
    qa_issue_counts_by_severity: dict[str, int] = {}
    qa_issue_counts_by_code: dict[str, int] = {}
    export_status = PilotStageStatus(attempted=False, completed=False)

    if translation_execution is not None and translation_execution.result.summary is not None:
        translated_segment_count = translation_execution.result.summary.translated_count
    if reinsertion_execution is not None:
        skipped_segment_count = reinsertion_execution.report.summary.skipped_segment_count
        outcome_report_path = artifacts_root / "07_reinsert" / "segment_outcomes.json"
        if outcome_report_path.exists():
            outcome_report = SegmentOutcomeReport.model_validate_json(outcome_report_path.read_text(encoding="utf-8"))
            problematic_segment_count = outcome_report.summary.problematic_segment_count
            initial_problematic_count = outcome_report.summary.initial_problematic_count
            recovered_after_retry_count = outcome_report.summary.outcome_counts.get("recovered_after_retry", 0)
            unresolved_after_retry_count = outcome_report.summary.unresolved_after_retry_count
            segment_outcome_counts = dict(outcome_report.summary.outcome_counts)
            segment_reason_code_counts = dict(outcome_report.summary.reason_code_counts)
    if qa_execution is not None:
        partial_support_segment_count = qa_execution.report.summary.support_counts_by_level.get(
            "partially_supported",
            0,
        )
        unsupported_segment_count = qa_execution.report.summary.support_counts_by_level.get(
            "unsupported",
            0,
        )
        qa_issue_counts_by_severity = dict(qa_execution.report.summary.issue_counts_by_severity)
        qa_issue_counts_by_code = dict(qa_execution.report.summary.issue_counts_by_code)
    if export_execution is not None:
        export_status = PilotStageStatus(
            attempted=True,
            completed=True,
            output_path=str(export_execution.output_docx),
            metadata={
                "release_ready": export_execution.report.release_ready,
                "acceptance_blocked": export_execution.report.acceptance_blocked,
                "modified_part_count": export_execution.report.modified_part_count,
            },
        )

    review_artifacts = []
    for path in [
        artifacts_root / "03_extract_content" / "summary.json",
        artifacts_root / "04_segment_protect" / "summary.json" if segment_count else None,
        artifacts_root / "06_translate" / "result.json" if translation_execution is not None else None,
        artifacts_root / "07_reinsert" / "report.json" if reinsertion_execution is not None else None,
        artifacts_root / "07_reinsert" / "retry_report.json" if reinsertion_execution is not None else None,
        artifacts_root / "07_reinsert" / "attention_segments.jsonl" if reinsertion_execution is not None else None,
        artifacts_root / "08_validate" / "qa_report.json" if qa_execution is not None else None,
        artifacts_root / "09_export" / "export_report.json" if export_execution is not None else None,
    ]:
        if path is not None and path.exists():
            review_artifacts.append(str(path))

    artifact_paths = {
        "pilot_summary": str(working_dir / "pilot_summary.json"),
        "review_checklist": str(working_dir / "pilot_review_checklist.txt"),
        "package_inspect": str(artifacts_root / "01_load_package" / "package_inspect.json"),
        "parts_summary": str(artifacts_root / "02_discover_parts" / "summary.json"),
        "extraction_summary": str(artifacts_root / "03_extract_content" / "summary.json"),
    }
    if segment_count:
        artifact_paths["segmentation_summary"] = str(artifacts_root / "04_segment_protect" / "summary.json")
    if translation_execution is not None:
        artifact_paths["translation_result"] = str(artifacts_root / "06_translate" / "result.json")
    if reinsertion_execution is not None:
        artifact_paths["reinsertion_report"] = str(artifacts_root / "07_reinsert" / "report.json")
        artifact_paths["segment_outcomes"] = str(artifacts_root / "07_reinsert" / "segment_outcomes.json")
        artifact_paths["review_table"] = str(artifacts_root / "07_reinsert" / "segment_review_table.csv")
        retry_report_path = artifacts_root / "07_reinsert" / "retry_report.json"
        if retry_report_path.exists():
            artifact_paths["retry_report"] = str(retry_report_path)
    if qa_execution is not None:
        artifact_paths["qa_report"] = str(artifacts_root / "08_validate" / "qa_report.json")
    if export_execution is not None:
        artifact_paths["export_report"] = str(artifacts_root / "09_export" / "export_report.json")
    if export_execution is not None and export_execution.output_docx is not None:
        artifact_paths["final_docx"] = str(export_execution.output_docx)
    elif reinsertion_execution is not None:
        artifact_paths["rebuilt_docx"] = str(reinsertion_execution.output_docx)

    notes = [
        "Pilot mode writes all artifacts into isolated pilot-specific work and output directories.",
        "Page-range selection is not supported by the current architecture; pilot scoping currently supports part filters and segment subset filters.",
    ]
    if selection.dry_run:
        notes.append("Dry-run translation was enabled for this pilot, so translated text was not produced by a live backend.")
    if partial_support_segment_count > 0:
        notes.append("Partially supported segments were detected; manual review is required before any larger run.")
    if unsupported_segment_count > 0:
        notes.append("Unsupported segments were detected; do not scale up until the real source document impact is understood.")

    return PilotSummaryReport(
        pilot_id=pilot_id,
        doc_id=doc_id,
        selection=selection,
        working_dir=working_dir,
        output_dir=output_dir,
        extracted_node_count=extraction_item_count,
        logical_segment_count=segment_count,
        translated_segment_count=translated_segment_count,
        skipped_segment_count=skipped_segment_count,
        problematic_segment_count=problematic_segment_count,
        initial_problematic_count=initial_problematic_count,
        recovered_after_retry_count=recovered_after_retry_count,
        unresolved_after_retry_count=unresolved_after_retry_count,
        partial_support_segment_count=partial_support_segment_count,
        unsupported_segment_count=unsupported_segment_count,
        segment_outcome_counts=segment_outcome_counts,
        segment_reason_code_counts=segment_reason_code_counts,
        qa_issue_counts_by_severity=qa_issue_counts_by_severity,
        qa_issue_counts_by_code=qa_issue_counts_by_code,
        export_status=export_status,
        artifact_paths=artifact_paths,
        review_artifacts=review_artifacts,
        notes=notes,
    )


def _pilot_review_checklist(summary: PilotSummaryReport) -> str:
    lines = [
        "DOCX Translation Pilot Review Checklist",
        f"Pilot ID: {summary.pilot_id}",
        f"Document ID: {summary.doc_id}",
        "",
        "Counts",
        f"- Extracted nodes: {summary.extracted_node_count}",
        f"- Logical segments: {summary.logical_segment_count}",
        f"- Translated segments: {summary.translated_segment_count}",
        f"- Skipped segments: {summary.skipped_segment_count}",
        f"- Initially problematic segments: {summary.initial_problematic_count}",
        f"- Recovered after retry: {summary.recovered_after_retry_count}",
        f"- Still unresolved after retry: {summary.unresolved_after_retry_count}",
        f"- Partially supported segments: {summary.partial_support_segment_count}",
        f"- Unsupported segments: {summary.unsupported_segment_count}",
        "",
        "Top Unresolved Reason Codes",
    ]
    reason_items = sorted(
        summary.segment_reason_code_counts.items(),
        key=lambda item: (-item[1], item[0]),
    )
    if reason_items:
        for code, count in reason_items[:8]:
            lines.append(f"- {code}: {count}")
    else:
        lines.append("- none")

    lines.extend(
        [
            "",
        "Required Artifact Checks",
        ]
    )
    for artifact in summary.review_artifacts:
        lines.append(f"- {artifact}")

    lines.extend(
        [
            "",
            "Manual DOCX Inspection",
            "- Open the rebuilt or exported DOCX in Word.",
            "- Check plain paragraphs, tables, headers/footers, and footnotes/endnotes.",
            "- Check any hyperlinks, bookmarks, fields, and highlighted passages that appear in the pilot slice.",
            "- Confirm protected identifiers, device codes, screen labels, and abbreviations remain unchanged.",
            "- If partially supported or unsupported counts are non-zero, treat the pilot as review-required.",
        ]
    )
    if summary.export_status.attempted and summary.export_status.output_path:
        lines.append(f"- Final pilot DOCX: {summary.export_status.output_path}")
    if summary.notes:
        lines.extend(["", "Notes"])
        lines.extend(f"- {note}" for note in summary.notes)
    return "\n".join(lines) + "\n"
