from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .core.enums import PartRole, ProviderKind, ReinsertionStatus, StageName
from .exceptions import PipelineError, StageNotImplementedError
from .models import (
    CandidateTextNode,
    ContextBuildSummary,
    ProviderConfig,
    QAReport,
    ReinsertionReport,
    RunManifest,
    Segment,
    TerminologyResources,
    TranslationContextBundle,
    TranslationContextPackage,
    TranslationRequest,
    TranslationResult,
    load_pipeline_config,
)
from .package import DocxExportService, PackageLoader, PartDiscoveryService
from .orchestration import (
    DEFAULT_STAGE_REGISTRY,
    list_stage_names,
    run_pilot,
    run_pipeline,
    run_single_stage,
    show_run_manifest,
)
from .providers import build_provider, build_translation_request_from_bundle
from .qa import PipelineQAValidator
from .storage import read_json, read_jsonl, write_json, write_jsonl
from .text import (
    CandidateNodeExtractor,
    ContextBuilderService,
    ReinsertionService,
    SegmentationService,
    TerminologyResourceLoader,
    build_segment_outcome_report,
    write_problematic_segments_csv,
)


def _stage_choices() -> list[str]:
    return sorted(set([stage_name.value for stage_name in list_stage_names()] + list(_stage_alias_map().keys())))


def _stage_alias_map() -> dict[str, StageName]:
    return {
        "inspect": StageName.LOAD_PACKAGE,
        "load": StageName.LOAD_PACKAGE,
        "discover": StageName.DISCOVER_PARTS,
        "extract": StageName.EXTRACT_CONTENT,
        "segment": StageName.SEGMENT_PROTECT,
        "segment-protect": StageName.SEGMENT_PROTECT,
        "context": StageName.BUILD_CONTEXT,
        "build-context": StageName.BUILD_CONTEXT,
        "translate": StageName.TRANSLATE,
        "reinsert": StageName.REINSERT,
        "rebuild": StageName.REINSERT,
        "qa": StageName.VALIDATE,
        "validate": StageName.VALIDATE,
        "export": StageName.EXPORT,
    }


def _coerce_stage_name(value: str | None) -> StageName | None:
    if value is None:
        return None
    alias_map = _stage_alias_map()
    if value in alias_map:
        return alias_map[value]
    return StageName(value)


def _pilot_stage_alias_map() -> dict[str, StageName]:
    return {
        "extract": StageName.EXTRACT_CONTENT,
        "extract-content": StageName.EXTRACT_CONTENT,
        "segment": StageName.SEGMENT_PROTECT,
        "segment-protect": StageName.SEGMENT_PROTECT,
        "build-context": StageName.BUILD_CONTEXT,
        "translate": StageName.TRANSLATE,
        "reinsert": StageName.REINSERT,
        "rebuild": StageName.REINSERT,
        "qa": StageName.VALIDATE,
        "validate": StageName.VALIDATE,
        "export": StageName.EXPORT,
    }


def _pilot_stage_choices() -> list[str]:
    return sorted(set([stage_name.value for stage_name in _pilot_stage_alias_map().values()] + list(_pilot_stage_alias_map().keys())))


def _coerce_pilot_stage_name(value: str | None) -> StageName:
    if value is None:
        return StageName.EXPORT
    alias_map = _pilot_stage_alias_map()
    if value in alias_map:
        return alias_map[value]
    return StageName(value)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="docx-pipeline",
        description="Run the DOCX translation pipeline stage by stage or end to end with artifact reuse, checkpointing, and resumability.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    list_stages_parser = subparsers.add_parser("list-stages", help="List registered pipeline stages in execution order.")
    list_stages_parser.add_argument("--verbose", action="store_true")
    list_stages_parser.add_argument("--json", action="store_true", dest="json_output")

    validate_parser = subparsers.add_parser("validate-config", help="Validate a pipeline TOML config file.")
    validate_parser.add_argument("--config", type=Path, required=True)

    inspect_parser = subparsers.add_parser("inspect-docx", help="Inspect a DOCX package directly.")
    inspect_parser.add_argument("docx_path", type=Path)

    list_parts_parser = subparsers.add_parser("list-parts", help="List package parts from a DOCX file.")
    list_parts_parser.add_argument("docx_path", type=Path)
    list_parts_parser.add_argument("--relevant-only", action="store_true")
    list_parts_parser.add_argument("--json", action="store_true", dest="json_output")

    extract_nodes_parser = subparsers.add_parser(
        "extract-nodes",
        help="Extract candidate visible OOXML text nodes from a DOCX file.",
    )
    extract_nodes_parser.add_argument("docx_path", type=Path)
    extract_nodes_parser.add_argument("--out", type=Path, required=True)

    segment_text_parser = subparsers.add_parser(
        "segment-text",
        help="Build logical translation segments and inline protected tokens from a DOCX file.",
    )
    segment_text_parser.add_argument("docx_path", type=Path)
    segment_text_parser.add_argument("--out", type=Path, required=True)

    build_payloads_parser = subparsers.add_parser(
        "build-payloads",
        help="Build translation-ready context payloads from logical segments and optional terminology resources.",
    )
    build_payloads_parser.add_argument("--segments", type=Path, required=True)
    build_payloads_parser.add_argument("--out", type=Path, required=True)
    build_payloads_parser.add_argument("--terminology", type=Path, action="append", default=[])
    build_payloads_parser.add_argument("--protected", type=Path, action="append", default=[])
    build_payloads_parser.add_argument("--abbreviations", type=Path, action="append", default=[])
    build_payloads_parser.add_argument("--translation-notes", type=Path, action="append", default=[])
    build_payloads_parser.add_argument("--source-language", default="cs")
    build_payloads_parser.add_argument("--target-language", default="bg")

    translate_segments_parser = subparsers.add_parser(
        "translate-segments",
        help="Build provider prompts and validated translation results from translation-ready payloads.",
    )
    translate_segments_parser.add_argument("payloads_path", type=Path)
    translate_segments_parser.add_argument("--out", type=Path, required=True)
    translate_segments_parser.add_argument("--provider-kind", choices=[kind.value for kind in ProviderKind], default=ProviderKind.LLM_JSON.value)
    translate_segments_parser.add_argument("--dry-run", action="store_true")
    translate_segments_parser.add_argument("--batch-size", type=int, default=20)
    translate_segments_parser.add_argument("--max-retries", type=int, default=2)
    translate_segments_parser.add_argument("--model")
    translate_segments_parser.add_argument(
        "--transport",
        choices=["unconfigured", "static_responses", "openai_compatible"],
        default="unconfigured",
    )
    translate_segments_parser.add_argument("--api-base-url")
    translate_segments_parser.add_argument("--endpoint-path", default="/chat/completions")
    translate_segments_parser.add_argument("--api-key-env-var", default="OPENAI_API_KEY")
    translate_segments_parser.add_argument("--api-key")
    translate_segments_parser.add_argument("--timeout-seconds", type=float, default=120.0)
    translate_segments_parser.add_argument(
        "--header",
        action="append",
        default=[],
        help="Extra HTTP header in NAME=VALUE form for the live transport.",
    )
    translate_segments_parser.add_argument("--response-file", type=Path, action="append", default=[])
    translate_segments_parser.add_argument("--source-language", default="cs")
    translate_segments_parser.add_argument("--target-language", default="bg")
    translate_segments_parser.add_argument("--prompts-out", type=Path)
    translate_segments_parser.add_argument("--attempts-out", type=Path)
    translate_segments_parser.add_argument("--request-out", type=Path)

    rebuild_docx_parser = subparsers.add_parser(
        "rebuild-docx",
        help="Reinsert validated translations into the original DOCX package and rebuild a translated DOCX.",
    )
    rebuild_docx_parser.add_argument("source_docx", type=Path)
    rebuild_docx_parser.add_argument("translations_path", type=Path)
    rebuild_docx_parser.add_argument("--out", type=Path, required=True)
    rebuild_docx_parser.add_argument("--segments", type=Path)
    rebuild_docx_parser.add_argument("--nodes", type=Path)
    rebuild_docx_parser.add_argument("--report-out", type=Path)
    rebuild_docx_parser.add_argument("--actions-out", type=Path)

    qa_report_parser = subparsers.add_parser(
        "qa-report",
        help="Build a machine-readable and human-readable QA report for a translated DOCX.",
    )
    qa_report_parser.add_argument("--source-docx", type=Path)
    qa_report_parser.add_argument("--source-artifacts", type=Path)
    qa_report_parser.add_argument("--nodes", type=Path)
    qa_report_parser.add_argument("--segments", type=Path)
    qa_report_parser.add_argument("--translations", type=Path, required=True)
    qa_report_parser.add_argument("--docx", type=Path, required=True)
    qa_report_parser.add_argument("--reinsert-report", type=Path)
    qa_report_parser.add_argument("--out", type=Path, required=True)
    qa_report_parser.add_argument("--issues-out", type=Path)
    qa_report_parser.add_argument("--summary-out", type=Path)
    qa_report_parser.add_argument("--terminology", type=Path, action="append", default=[])
    qa_report_parser.add_argument("--protected", type=Path, action="append", default=[])
    qa_report_parser.add_argument("--abbreviations", type=Path, action="append", default=[])
    qa_report_parser.add_argument("--source-language", default="cs")
    qa_report_parser.add_argument("--target-language", default="bg")

    export_docx_parser = subparsers.add_parser(
        "export-docx",
        help="Finalize a rebuilt DOCX from existing reinsertion and QA artifacts into an explicit export output.",
    )
    export_docx_parser.add_argument("--source-artifacts", type=Path)
    export_docx_parser.add_argument("--source-docx", type=Path)
    export_docx_parser.add_argument("--rebuilt-docx", type=Path)
    export_docx_parser.add_argument("--reinsert-report", type=Path)
    export_docx_parser.add_argument("--qa-report", type=Path)
    export_docx_parser.add_argument("--out", type=Path, required=True)
    export_docx_parser.add_argument("--report-out", type=Path)

    pilot_run_parser = subparsers.add_parser(
        "pilot-run",
        help="Run an isolated pilot workflow on a small DOCX sample with optional part and segment subset filters.",
    )
    pilot_run_parser.add_argument("--config", type=Path, required=True)
    pilot_run_parser.add_argument("--pilot-id")
    pilot_run_parser.add_argument("--part-name", action="append", default=[], help="Restrict the pilot to one or more exact OOXML part names, such as word/document.xml or word/header1.xml.")
    pilot_run_parser.add_argument("--part-role", action="append", default=[], choices=[role.value for role in PartRole], help="Restrict the pilot to one or more part roles, such as document, header, or footer.")
    pilot_run_parser.add_argument("--segment-id", action="append", default=[], help="Restrict the pilot to one or more exact logical segment IDs after segmentation.")
    pilot_run_parser.add_argument("--segment-offset", type=int, default=0, help="Skip the first N logical segments after segmentation before applying --segment-limit.")
    pilot_run_parser.add_argument("--segment-limit", type=int, help="Keep only the first N logical segments after filtering.")
    pilot_run_parser.add_argument("--to-stage", choices=_pilot_stage_choices(), default="export", help="Stop the pilot at a specific stage. Defaults to export.")
    pilot_run_parser.add_argument("--dry-run", action="store_true", help="Force provider dry-run mode for this pilot execution.")

    run_parser = subparsers.add_parser("run", help="Run a stage range through the pipeline skeleton.")
    run_parser.add_argument("--config", type=Path, required=True)
    run_parser.add_argument("--from-stage", choices=_stage_choices())
    run_parser.add_argument("--to-stage", choices=_stage_choices())
    run_parser.add_argument("--run-id")
    run_parser.add_argument("--resume", action="store_true", help="Resume an existing run by reusing completed checkpoints and artifact manifests.")
    run_parser.add_argument("--dry-run", action="store_true", help="Force provider dry-run mode for this pipeline execution.")

    stage_parser = subparsers.add_parser("stage", help="Run a single stage in the pipeline skeleton.")
    stage_parser.add_argument("--config", type=Path, required=True)
    stage_parser.add_argument("--name", choices=_stage_choices(), required=True)
    stage_parser.add_argument("--run-id")
    stage_parser.add_argument("--resume", action="store_true", help="Resume an existing run and reuse completed dependency artifacts where available.")
    stage_parser.add_argument("--dry-run", action="store_true", help="Force provider dry-run mode for this stage execution.")

    show_run_parser = subparsers.add_parser("show-run", help="Show a saved run manifest as JSON.")
    show_run_parser.add_argument("--run-id", required=True)
    show_run_parser.add_argument("--working-dir", type=Path, default=Path("work"))

    return parser


def _print_manifest(manifest: RunManifest) -> None:
    print(json.dumps(manifest.model_dump(mode="json"), ensure_ascii=False, indent=2, sort_keys=True))


def _list_registered_stages(*, verbose: bool = False, json_output: bool = False) -> int:
    definitions = DEFAULT_STAGE_REGISTRY.list()
    reverse_aliases: dict[StageName, list[str]] = {}
    for alias, stage_name in _stage_alias_map().items():
        reverse_aliases.setdefault(stage_name, []).append(alias)

    if json_output:
        payload = [
            {
                "name": definition.name.value,
                "order": definition.order,
                "description": definition.description,
                "dependencies": [dependency.value for dependency in definition.dependencies],
                "aliases": sorted(reverse_aliases.get(definition.name, [])),
            }
            for definition in definitions
        ]
        print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
        return 0

    for definition in definitions:
        if not verbose:
            print(definition.name.value)
            continue
        aliases = ", ".join(sorted(reverse_aliases.get(definition.name, []))) or "-"
        dependencies = ", ".join(dependency.value for dependency in definition.dependencies) or "-"
        print(f"{definition.order}. {definition.name.value}")
        print(f"   aliases: {aliases}")
        print(f"   depends_on: {dependencies}")
        print(f"   description: {definition.description}")
    return 0


def _inspect_docx(docx_path: Path) -> int:
    package = PackageLoader().open(docx_path)
    relevant_parts = PartDiscoveryService().relevant_parts(package)
    payload = package.inspect_summary()
    payload["relevant_parts"] = [
        {
            "part_name": part.part_name,
            "role": part.role.value,
            "root_tag": part.root_tag,
            "discovery_reason": part.discovery_reason,
        }
        for part in relevant_parts
    ]
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def _list_parts(docx_path: Path, *, relevant_only: bool = False, json_output: bool = False) -> int:
    package = PackageLoader().open(docx_path)
    discovery = PartDiscoveryService()
    parts = discovery.relevant_parts(package) if relevant_only else discovery.list_parts(package)

    if json_output:
        payload = [part.model_dump(mode="json") for part in parts]
        print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
        return 0

    for part in parts:
        root_display = part.root_local_name or part.root_tag or "-"
        relevant = "yes" if part.is_relevant_text_part else "no"
        print(f"{part.part_name}\t{part.role.value}\t{relevant}\t{root_display}")
    return 0


def _extract_nodes(docx_path: Path, out_path: Path) -> int:
    loader = PackageLoader()
    package = loader.open(docx_path)
    parts = PartDiscoveryService().relevant_parts(package)
    extraction = CandidateNodeExtractor().extract(package=package, parts=parts)

    payload = {
        "doc_id": package.doc_id,
        "source_docx": str(package.source_path),
        "item_count": extraction.summary.item_count,
        "translatable_count": extraction.summary.translatable_count,
        "protected_count": extraction.summary.protected_count,
        "ambiguous_count": extraction.summary.ambiguous_count,
        "summary": extraction.summary,
        "items": list(extraction.items),
    }
    write_json(out_path, payload)
    print(f"Wrote {extraction.summary.item_count} candidate node(s) to {out_path}")
    return 0


def _segment_text(docx_path: Path, out_path: Path) -> int:
    loader = PackageLoader()
    package = loader.open(docx_path)
    parts = PartDiscoveryService().relevant_parts(package)
    extraction = CandidateNodeExtractor().extract(package=package, parts=parts)
    segmentation = SegmentationService().segment(
        package=package,
        items=extraction.items,
        extraction_summary=extraction.summary,
    )

    payload = {
        "doc_id": package.doc_id,
        "source_docx": str(package.source_path),
        "extracted_node_count": segmentation.summary.extracted_node_count,
        "logical_segment_count": segmentation.summary.logical_segment_count,
        "token_count": segmentation.summary.token_count,
        "review_segment_count": segmentation.summary.review_segment_count,
        "summary": segmentation.summary,
        "segments": list(segmentation.segments),
        "tokens": list(segmentation.tokens),
    }
    write_json(out_path, payload)
    print(f"Wrote {segmentation.summary.logical_segment_count} logical segment(s) to {out_path}")
    return 0


def _load_segments_input(path: Path) -> list[Segment]:
    segments, _ = _load_segments_bundle_input(path)
    return segments


def _load_segments_bundle_input(path: Path) -> tuple[list[Segment], dict[str, object]]:
    if path.suffix.lower() == ".jsonl":
        return [Segment.model_validate(record) for record in read_jsonl(path)], {}

    payload = read_json(path)
    if isinstance(payload, dict) and isinstance(payload.get("segments"), list):
        metadata = {
            "doc_id": payload.get("doc_id"),
            "source_docx": payload.get("source_docx"),
        }
        return [Segment.model_validate(record) for record in payload["segments"]], metadata
    if isinstance(payload, list):
        return [Segment.model_validate(record) for record in payload], {}
    raise PipelineError(
        f"Unsupported segments input shape for {path}. Expected a JSONL file or a JSON payload with a 'segments' list."
    )


def _load_candidate_nodes_input(path: Path) -> list[CandidateTextNode]:
    if path.suffix.lower() == ".jsonl":
        return [CandidateTextNode.model_validate(record) for record in read_jsonl(path)]

    payload = read_json(path)
    if isinstance(payload, dict) and isinstance(payload.get("items"), list):
        return [CandidateTextNode.model_validate(record) for record in payload["items"]]
    if isinstance(payload, list):
        return [CandidateTextNode.model_validate(record) for record in payload]
    raise PipelineError(
        f"Unsupported node input shape for {path}. Expected a JSONL file or a JSON payload with an 'items' list."
    )


def _load_translation_result_input(path: Path) -> TranslationResult:
    payload = read_json(path)
    if isinstance(payload, dict) and isinstance(payload.get("result"), dict):
        payload = payload["result"]
    return TranslationResult.model_validate(payload)


def _load_translation_request_input(path: Path) -> TranslationRequest:
    payload = read_json(path)
    return TranslationRequest.model_validate(payload)


def _load_reinsertion_report_input(path: Path) -> ReinsertionReport:
    payload = read_json(path)
    return ReinsertionReport.model_validate(payload)


def _load_qa_report_input(path: Path) -> QAReport:
    payload = read_json(path)
    return QAReport.model_validate(payload)


def _resolve_source_artifact_inputs(
    *,
    source_artifacts_dir: Path | None,
    source_docx: Path | None,
    nodes_path: Path | None,
    segments_path: Path | None,
    reinsert_report_path: Path | None,
) -> tuple[Path, Path, Path, Path | None]:
    if source_artifacts_dir is None:
        if source_docx is None or nodes_path is None or segments_path is None:
            raise PipelineError(
                "qa-report requires either --source-artifacts or explicit --source-docx, --nodes, and --segments inputs."
            )
        return source_docx, nodes_path, segments_path, reinsert_report_path

    base_dir = source_artifacts_dir.resolve()

    def first_existing(*relative_paths: str) -> Path | None:
        for relative_path in relative_paths:
            candidate = base_dir / relative_path
            if candidate.exists():
                return candidate
        return None

    resolved_source_docx = source_docx or first_existing("01_load_package/source_package.docx")
    resolved_nodes = nodes_path or first_existing("03_extract_content/candidate_nodes.jsonl")
    resolved_segments = segments_path or first_existing("04_segment_protect/segments.jsonl")
    resolved_reinsert_report = reinsert_report_path or first_existing("07_reinsert/report.json")

    if resolved_source_docx is None or resolved_nodes is None or resolved_segments is None:
        raise PipelineError(
            "Could not resolve required source artifacts. Expected at least "
            "01_load_package/source_package.docx, 03_extract_content/candidate_nodes.jsonl, "
            "and 04_segment_protect/segments.jsonl under --source-artifacts, or pass them explicitly."
        )

    return resolved_source_docx, resolved_nodes, resolved_segments, resolved_reinsert_report


def _resolve_export_artifact_inputs(
    *,
    source_artifacts_dir: Path | None,
    source_docx: Path | None,
    rebuilt_docx: Path | None,
    reinsert_report_path: Path | None,
    qa_report_path: Path | None,
) -> tuple[Path, Path, Path, Path]:
    if source_artifacts_dir is None:
        if source_docx is None or rebuilt_docx is None or reinsert_report_path is None or qa_report_path is None:
            raise PipelineError(
                "export-docx requires either --source-artifacts or explicit --source-docx, --rebuilt-docx, "
                "--reinsert-report, and --qa-report inputs."
            )
        return source_docx, rebuilt_docx, reinsert_report_path, qa_report_path

    base_dir = source_artifacts_dir.resolve()

    def first_existing(*relative_paths: str) -> Path | None:
        for relative_path in relative_paths:
            candidate = base_dir / relative_path
            if candidate.exists():
                return candidate
        return None

    resolved_source_docx = source_docx or first_existing("01_load_package/source_package.docx")
    resolved_rebuilt_docx = rebuilt_docx or first_existing("07_reinsert/translated_package.docx")
    resolved_reinsert_report = reinsert_report_path or first_existing("07_reinsert/report.json")
    resolved_qa_report = qa_report_path or first_existing("08_validate/qa_report.json")

    if (
        resolved_source_docx is None
        or resolved_rebuilt_docx is None
        or resolved_reinsert_report is None
        or resolved_qa_report is None
    ):
        raise PipelineError(
            "Could not resolve required export artifacts. Expected at least "
            "01_load_package/source_package.docx, 07_reinsert/translated_package.docx, "
            "07_reinsert/report.json, and 08_validate/qa_report.json under --source-artifacts, "
            "or pass them explicitly."
        )

    return resolved_source_docx, resolved_rebuilt_docx, resolved_reinsert_report, resolved_qa_report


def _build_payloads(
    *,
    segments_path: Path,
    out_path: Path,
    terminology_files: Sequence[Path],
    protected_files: Sequence[Path],
    abbreviation_files: Sequence[Path],
    translation_note_files: Sequence[Path],
    source_language: str,
    target_language: str,
) -> int:
    segments, segment_bundle_metadata = _load_segments_bundle_input(segments_path)
    resources = TerminologyResourceLoader().load(
        glossary_files=terminology_files,
        protected_term_files=protected_files,
        abbreviation_files=abbreviation_files,
        translation_note_files=translation_note_files,
    )
    built = ContextBuilderService().build(
        segments=segments,
        resources=resources,
        source_language=source_language,
        target_language=target_language,
    )
    payload = TranslationContextBundle(
        source_language=source_language,
        target_language=target_language,
        items=list(built.items),
        summary=built.summary,
        resources=built.resources,
        metadata={
            "segments_path": str(segments_path.resolve()),
            "doc_id": segment_bundle_metadata.get("doc_id"),
            "source_docx": segment_bundle_metadata.get("source_docx"),
            "global_translation_notes": list(built.resources.translation_notes),
        },
    )
    write_json(out_path, payload)
    print(f"Wrote {built.summary.context_count} translation context package(s) to {out_path}")
    return 0


def _load_context_bundle_input(
    path: Path,
    *,
    source_language: str,
    target_language: str,
) -> TranslationContextBundle:
    if path.suffix.lower() == ".jsonl":
        items = [TranslationContextPackage.model_validate(record) for record in read_jsonl(path)]
        return TranslationContextBundle(
            source_language=source_language,
            target_language=target_language,
            items=items,
            summary=ContextBuildSummary(segment_count=len(items), context_count=len(items)),
            resources=TerminologyResources(),
            metadata={"contexts_path": str(path.resolve())},
        )

    payload = read_json(path)
    if isinstance(payload, dict) and isinstance(payload.get("items"), list):
        return TranslationContextBundle.model_validate(payload)
    if isinstance(payload, list):
        items = [TranslationContextPackage.model_validate(record) for record in payload]
        return TranslationContextBundle(
            source_language=source_language,
            target_language=target_language,
            items=items,
            summary=ContextBuildSummary(segment_count=len(items), context_count=len(items)),
            resources=TerminologyResources(),
            metadata={"contexts_path": str(path.resolve())},
        )
    raise PipelineError(
        f"Unsupported translation payload shape for {path}. Expected a bundle JSON with an 'items' list, a JSON array, or JSONL."
    )


def _translate_segments(
    *,
    payloads_path: Path,
    out_path: Path,
    provider_kind: ProviderKind,
    dry_run: bool,
    batch_size: int,
    max_retries: int,
    model_name: str | None,
    transport: str,
    api_base_url: str | None,
    endpoint_path: str,
    api_key_env_var: str | None,
    api_key: str | None,
    timeout_seconds: float,
    headers: Sequence[str],
    response_files: Sequence[Path],
    source_language: str,
    target_language: str,
    prompts_out: Path | None,
    attempts_out: Path | None,
    request_out: Path | None,
) -> int:
    bundle = _load_context_bundle_input(
        payloads_path,
        source_language=source_language,
        target_language=target_language,
    )
    extra_headers: dict[str, str] = {}
    for header in headers:
        if "=" not in header:
            raise PipelineError(f"Invalid --header value '{header}'. Expected NAME=VALUE.")
        name, value = header.split("=", 1)
        if not name.strip():
            raise PipelineError(f"Invalid --header value '{header}'. Header name must not be empty.")
        extra_headers[name.strip()] = value

    provider_config = ProviderConfig(
        kind=provider_kind,
        dry_run=dry_run,
        batch_size=batch_size,
        max_retries=max_retries,
        model_name=model_name,
        transport=transport,
        api_base_url=api_base_url,
        endpoint_path=endpoint_path,
        api_key_env_var=api_key_env_var,
        api_key=api_key,
        timeout_seconds=timeout_seconds,
        response_files=list(response_files),
        options={"extra_headers": extra_headers} if extra_headers else {},
    )
    request = build_translation_request_from_bundle(bundle, provider_config=provider_config)
    execution = build_provider(provider_config).translate(request, provider_config=provider_config)

    prompt_path = prompts_out or out_path.with_name(f"{out_path.stem}.prompts.jsonl")
    attempt_path = attempts_out or out_path.with_name(f"{out_path.stem}.attempts.jsonl")
    request_path = request_out or out_path.with_name(f"{out_path.stem}.request.json")

    from .storage import write_jsonl

    write_json(request_path, execution.request)
    write_jsonl(prompt_path, execution.prompts)
    write_jsonl(attempt_path, execution.attempts)
    write_json(out_path, execution.result)

    translated_count = execution.result.summary.translated_count if execution.result.summary is not None else 0
    print(
        f"Wrote {len(execution.result.items)} translation result item(s) to {out_path} "
        f"(translated={translated_count}, dry_run={execution.result.dry_run})"
    )
    print(f"Prompt batches: {prompt_path}")
    print(f"Attempt log: {attempt_path}")
    return 0


def _default_sidecar_path(out_path: Path, suffix: str) -> Path:
    return out_path.with_name(f"{out_path.stem}.{suffix}")


def _rebuild_docx(
    *,
    source_docx: Path,
    translations_path: Path,
    out_path: Path,
    segments_path: Path | None,
    nodes_path: Path | None,
    report_out: Path | None,
    actions_out: Path | None,
) -> int:
    loader = PackageLoader()
    package = loader.open(source_docx)
    parts = PartDiscoveryService().relevant_parts(package)

    if nodes_path is not None:
        items = _load_candidate_nodes_input(nodes_path)
    else:
        items = CandidateNodeExtractor().extract(package=package, parts=parts).items

    if segments_path is not None:
        segments = _load_segments_input(segments_path)
    else:
        segments = SegmentationService().segment(
            package=package,
            items=items,
            extraction_summary=None,
        ).segments

    translation_result = _load_translation_result_input(translations_path)
    execution = ReinsertionService().reinsert(
        package=package,
        segments=segments,
        extraction_items=items,
        translation_result=translation_result,
        output_docx=out_path,
    )
    translation_request_path = translations_path.with_name(f"{translations_path.stem}.request.json")
    translation_request = (
        _load_translation_request_input(translation_request_path)
        if translation_request_path.exists()
        else None
    )
    enriched_report, outcome_report = build_segment_outcome_report(
        segments=segments,
        translation_result=translation_result,
        reinsertion_report=execution.report,
        translation_request=translation_request,
    )

    effective_report_path = report_out or _default_sidecar_path(out_path, "report.json")
    effective_actions_path = actions_out or _default_sidecar_path(out_path, "segment_actions.jsonl")
    attention_path = _default_sidecar_path(out_path, "attention_segments.jsonl")
    outcome_report_path = _default_sidecar_path(out_path, "segment_outcomes.json")
    review_table_path = _default_sidecar_path(out_path, "segment_review_table.csv")
    write_json(effective_report_path, enriched_report)
    write_jsonl(effective_actions_path, enriched_report.segments)
    write_jsonl(
        attention_path,
        [record for record in enriched_report.segments if record.status != ReinsertionStatus.REINSERTED],
    )
    write_json(outcome_report_path, outcome_report)
    write_problematic_segments_csv(report=outcome_report, path=review_table_path)

    print(
        f"Rebuilt DOCX at {execution.output_docx} "
        f"(reinserted={enriched_report.summary.reinserted_segment_count}, "
        f"skipped={enriched_report.summary.skipped_segment_count}, "
        f"review={enriched_report.summary.review_segment_count})"
    )
    print(f"Report: {effective_report_path}")
    print(f"Segment actions: {effective_actions_path}")
    print(f"Attention segments: {attention_path}")
    print(f"Segment outcomes: {outcome_report_path}")
    print(f"Review CSV: {review_table_path}")
    return 0


def _qa_report(
    *,
    source_docx: Path | None,
    source_artifacts_dir: Path | None,
    nodes_path: Path | None,
    segments_path: Path | None,
    translations_path: Path,
    translated_docx: Path,
    reinsert_report_path: Path | None,
    out_path: Path,
    issues_out: Path | None,
    summary_out: Path | None,
    terminology_files: Sequence[Path],
    protected_files: Sequence[Path],
    abbreviation_files: Sequence[Path],
    source_language: str,
    target_language: str,
) -> int:
    resolved_source_docx, resolved_nodes_path, resolved_segments_path, resolved_reinsert_report_path = (
        _resolve_source_artifact_inputs(
            source_artifacts_dir=source_artifacts_dir,
            source_docx=source_docx,
            nodes_path=nodes_path,
            segments_path=segments_path,
            reinsert_report_path=reinsert_report_path,
        )
    )

    source_package = PackageLoader().open(resolved_source_docx)
    extraction_items = _load_candidate_nodes_input(resolved_nodes_path)
    segments = _load_segments_input(resolved_segments_path)
    translation_result = _load_translation_result_input(translations_path)
    reinsertion_report = (
        _load_reinsertion_report_input(resolved_reinsert_report_path)
        if resolved_reinsert_report_path is not None
        else None
    )
    terminology_resources = TerminologyResourceLoader().load(
        glossary_files=terminology_files,
        protected_term_files=protected_files,
        abbreviation_files=abbreviation_files,
    )

    execution = PipelineQAValidator().validate(
        source_package=source_package,
        extraction_items=extraction_items,
        segments=segments,
        translation_result=translation_result,
        translated_docx=translated_docx,
        terminology_resources=terminology_resources,
        reinsertion_report=reinsertion_report,
        source_language=source_language,
        target_language=target_language,
    )

    effective_issues_path = issues_out or _default_sidecar_path(out_path, "issues.jsonl")
    effective_summary_path = summary_out or _default_sidecar_path(out_path, "summary.txt")

    write_json(out_path, execution.report)
    write_jsonl(effective_issues_path, execution.report.issues)
    effective_summary_path.parent.mkdir(parents=True, exist_ok=True)
    effective_summary_path.write_text(execution.summary_text, encoding="utf-8")

    print(
        f"Wrote QA report to {out_path} "
        f"(errors={execution.report.summary.error_count}, "
        f"warnings={execution.report.summary.warning_count}, "
        f"info={execution.report.summary.info_count})"
    )
    print(f"Issues: {effective_issues_path}")
    print(f"Summary: {effective_summary_path}")
    return 0


def _export_docx(
    *,
    source_artifacts_dir: Path | None,
    source_docx: Path | None,
    rebuilt_docx: Path | None,
    reinsert_report_path: Path | None,
    qa_report_path: Path | None,
    out_path: Path,
    report_out: Path | None,
) -> int:
    resolved_source_docx, resolved_rebuilt_docx, resolved_reinsert_report_path, resolved_qa_report_path = (
        _resolve_export_artifact_inputs(
            source_artifacts_dir=source_artifacts_dir,
            source_docx=source_docx,
            rebuilt_docx=rebuilt_docx,
            reinsert_report_path=reinsert_report_path,
            qa_report_path=qa_report_path,
        )
    )

    source_package = PackageLoader().open(resolved_source_docx)
    reinsertion_report = _load_reinsertion_report_input(resolved_reinsert_report_path)
    qa_report = _load_qa_report_input(resolved_qa_report_path)

    execution = DocxExportService().export(
        rebuilt_docx=resolved_rebuilt_docx,
        output_docx=out_path,
        reinsertion_report=reinsertion_report,
        qa_report=qa_report,
        source_docx=resolved_source_docx,
        source_entry_count=source_package.entry_count,
    )

    effective_report_path = report_out or _default_sidecar_path(out_path, "export_report.json")
    write_json(effective_report_path, execution.report)

    print(
        f"Exported DOCX to {execution.output_docx} "
        f"(modified_parts={execution.report.modified_part_count}, "
        f"untouched_parts={execution.report.untouched_parts_count}, "
        f"release_ready={execution.report.release_ready})"
    )
    print(f"Export report: {effective_report_path}")
    return 0


def _pilot_run(
    *,
    config_path: Path,
    pilot_id: str | None,
    part_names: Sequence[str],
    part_roles: Sequence[str],
    segment_ids: Sequence[str],
    segment_offset: int,
    segment_limit: int | None,
    to_stage: StageName,
    dry_run: bool,
) -> int:
    summary = run_pilot(
        config_path=config_path,
        pilot_id=pilot_id,
        selected_part_names=part_names,
        selected_part_roles=[PartRole(value) for value in part_roles],
        selected_segment_ids=segment_ids,
        segment_offset=segment_offset,
        segment_limit=segment_limit,
        dry_run=dry_run,
        to_stage=to_stage,
    )
    print(
        f"Pilot {summary.pilot_id} completed "
        f"(nodes={summary.extracted_node_count}, "
        f"segments={summary.logical_segment_count}, "
        f"translated={summary.translated_segment_count}, "
        f"skipped={summary.skipped_segment_count}, "
        f"partial={summary.partial_support_segment_count}, "
        f"unsupported={summary.unsupported_segment_count})"
    )
    if "final_docx" in summary.artifact_paths:
        print(f"Final pilot DOCX: {summary.artifact_paths['final_docx']}")
    elif "rebuilt_docx" in summary.artifact_paths:
        print(f"Rebuilt pilot DOCX: {summary.artifact_paths['rebuilt_docx']}")
    print(f"Pilot summary: {summary.artifact_paths['pilot_summary']}")
    print(f"Review checklist: {summary.artifact_paths['review_checklist']}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "list-stages":
            return _list_registered_stages(verbose=args.verbose, json_output=args.json_output)

        if args.command == "validate-config":
            config = load_pipeline_config(args.config)
            print(
                f"Config OK: project={config.project.name} "
                f"source={config.project.source_language} target={config.project.target_language}"
            )
            return 0

        if args.command == "inspect-docx":
            return _inspect_docx(args.docx_path)

        if args.command == "list-parts":
            return _list_parts(
                args.docx_path,
                relevant_only=args.relevant_only,
                json_output=args.json_output,
            )

        if args.command == "extract-nodes":
            return _extract_nodes(args.docx_path, args.out)

        if args.command == "segment-text":
            return _segment_text(args.docx_path, args.out)

        if args.command == "build-payloads":
            return _build_payloads(
                segments_path=args.segments,
                out_path=args.out,
                terminology_files=args.terminology,
                protected_files=args.protected,
                abbreviation_files=args.abbreviations,
                translation_note_files=args.translation_notes,
                source_language=args.source_language,
                target_language=args.target_language,
            )

        if args.command == "translate-segments":
            return _translate_segments(
                payloads_path=args.payloads_path,
                out_path=args.out,
                provider_kind=ProviderKind(args.provider_kind),
                dry_run=args.dry_run,
                batch_size=args.batch_size,
                max_retries=args.max_retries,
                model_name=args.model,
                transport=args.transport,
                api_base_url=args.api_base_url,
                endpoint_path=args.endpoint_path,
                api_key_env_var=args.api_key_env_var,
                api_key=args.api_key,
                timeout_seconds=args.timeout_seconds,
                headers=args.header,
                response_files=args.response_file,
                source_language=args.source_language,
                target_language=args.target_language,
                prompts_out=args.prompts_out,
                attempts_out=args.attempts_out,
                request_out=args.request_out,
            )

        if args.command == "rebuild-docx":
            return _rebuild_docx(
                source_docx=args.source_docx,
                translations_path=args.translations_path,
                out_path=args.out,
                segments_path=args.segments,
                nodes_path=args.nodes,
                report_out=args.report_out,
                actions_out=args.actions_out,
            )

        if args.command == "qa-report":
            return _qa_report(
                source_docx=args.source_docx,
                source_artifacts_dir=args.source_artifacts,
                nodes_path=args.nodes,
                segments_path=args.segments,
                translations_path=args.translations,
                translated_docx=args.docx,
                reinsert_report_path=args.reinsert_report,
                out_path=args.out,
                issues_out=args.issues_out,
                summary_out=args.summary_out,
                terminology_files=args.terminology,
                protected_files=args.protected,
                abbreviation_files=args.abbreviations,
                source_language=args.source_language,
                target_language=args.target_language,
            )

        if args.command == "export-docx":
            return _export_docx(
                source_artifacts_dir=args.source_artifacts,
                source_docx=args.source_docx,
                rebuilt_docx=args.rebuilt_docx,
                reinsert_report_path=args.reinsert_report,
                qa_report_path=args.qa_report,
                out_path=args.out,
                report_out=args.report_out,
            )

        if args.command == "pilot-run":
            return _pilot_run(
                config_path=args.config,
                pilot_id=args.pilot_id,
                part_names=args.part_name,
                part_roles=args.part_role,
                segment_ids=args.segment_id,
                segment_offset=args.segment_offset,
                segment_limit=args.segment_limit,
                to_stage=_coerce_pilot_stage_name(args.to_stage),
                dry_run=args.dry_run,
            )

        if args.command == "run":
            manifest = run_pipeline(
                config_path=args.config,
                from_stage=_coerce_stage_name(args.from_stage),
                to_stage=_coerce_stage_name(args.to_stage),
                run_id=args.run_id,
                resume=args.resume,
                dry_run=args.dry_run,
            )
            _print_manifest(manifest)
            return 0

        if args.command == "stage":
            manifest = run_single_stage(
                config_path=args.config,
                stage_name=_coerce_stage_name(args.name),
                run_id=args.run_id,
                resume=args.resume,
                dry_run=args.dry_run,
            )
            _print_manifest(manifest)
            return 0

        if args.command == "show-run":
            manifest = show_run_manifest(working_dir=args.working_dir, run_id=args.run_id)
            _print_manifest(manifest)
            return 0
    except StageNotImplementedError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except PipelineError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    parser.error(f"Unknown command: {args.command}")
    return 1
