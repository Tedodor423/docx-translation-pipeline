from __future__ import annotations

from collections import Counter

from ..core.enums import ReinsertionStatus, StageName
from ..exceptions import PipelineError
from ..models import (
    ArtifactRef,
    CandidateTextNode,
    ExtractionArtifact,
    PackageLoadArtifact,
    ReinsertionArtifact,
    Segment,
    SegmentationArtifact,
    TranslationRequest,
    TranslationArtifact,
    TranslationResult,
)
from ..package import PackageLoader, PartDiscoveryService
from ..storage import (
    document_directory,
    read_json,
    read_jsonl,
    sha256_file,
    stage_directory,
    write_json,
    write_jsonl,
)
from ..text import (
    CandidateNodeExtractor,
    ReinsertionService,
    ReviewRetryService,
    SegmentationService,
    build_segment_outcome_report,
    write_problematic_segments_csv,
)
from .base import BaseStage, StageContext


class ReinsertStage(BaseStage):
    name = StageName.REINSERT
    dependencies = (
        StageName.LOAD_PACKAGE,
        StageName.EXTRACT_CONTENT,
        StageName.SEGMENT_PROTECT,
        StageName.TRANSLATE,
    )
    description = "Reinsert translated visible text into original OOXML without structural damage."

    def run(self, context: StageContext) -> ReinsertionArtifact:
        package = self._resolve_package(context)
        context.run_manifest.doc_id = package.doc_id

        extraction_items = self._resolve_extraction_items(context, package=package)
        segments = self._resolve_segments(context, package=package, extraction_items=extraction_items)
        translation_result = self._resolve_translation_result(context)

        document_dir = document_directory(context.working_dir, package.doc_id)
        artifact_dir = stage_directory(document_dir, 7, self.name)
        artifact_dir.mkdir(parents=True, exist_ok=True)

        rebuilt_docx_path = artifact_dir / "translated_package.docx"
        reinsertion_service = ReinsertionService(
            unsafe_disable_review_filters=context.config.reinsert.unsafe_disable_review_filters,
            unsafe_allow_non_translatable_replacement=context.config.reinsert.unsafe_allow_non_translatable_replacement,
            unsafe_allow_mixed_formatting_replacement=context.config.reinsert.unsafe_allow_mixed_formatting_replacement,
            unsafe_ignore_reported_token_mismatch=context.config.reinsert.unsafe_ignore_reported_token_mismatch,
        )
        execution = reinsertion_service.reinsert(
            package=package,
            segments=segments,
            extraction_items=extraction_items,
            translation_result=translation_result,
            output_docx=rebuilt_docx_path,
        )
        translation_request = self._resolve_translation_request(context)
        enriched_report, outcome_report = build_segment_outcome_report(
            segments=segments,
            translation_result=translation_result,
            reinsertion_report=execution.report,
            translation_request=translation_request,
        )
        retry_pass = (
            ReviewRetryService(reinsertion_service=reinsertion_service).retry_retriable_segments(
                package=package,
                segments=segments,
                extraction_items=extraction_items,
                provider_config=context.config.provider,
                translation_request=translation_request,
                translation_result=translation_result,
                reinsertion_report=enriched_report,
                outcome_report=outcome_report,
                output_docx=rebuilt_docx_path,
            )
            if translation_request is not None
            else None
        )
        if retry_pass is not None:
            execution = retry_pass.reinsertion_execution
            enriched_report = retry_pass.reinsertion_execution.report
            outcome_report = retry_pass.outcome_report

        segment_actions_path = artifact_dir / "segment_actions.jsonl"
        attention_segments_path = artifact_dir / "attention_segments.jsonl"
        outcome_report_path = artifact_dir / "segment_outcomes.json"
        review_table_path = artifact_dir / "segment_review_table.csv"
        retry_attempts_path = artifact_dir / "retry_attempts.jsonl"
        retry_report_path = artifact_dir / "retry_report.json"
        report_path = artifact_dir / "report.json"

        write_jsonl(segment_actions_path, enriched_report.segments)
        write_jsonl(
            attention_segments_path,
            [record for record in enriched_report.segments if record.status != ReinsertionStatus.REINSERTED],
        )
        write_json(outcome_report_path, outcome_report)
        write_problematic_segments_csv(report=outcome_report, path=review_table_path)
        if retry_pass is not None:
            write_jsonl(retry_attempts_path, retry_pass.retry_report.attempts)
            write_json(retry_report_path, retry_pass.retry_report)
        write_json(report_path, enriched_report)

        package_ref = ArtifactRef(
            path=rebuilt_docx_path,
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            description="Rebuilt DOCX package with translated visible text reinserted into supported OOXML blocks.",
            sha256=sha256_file(rebuilt_docx_path),
        )
        segment_actions_ref = ArtifactRef(
            path=segment_actions_path,
            media_type="application/jsonl",
            description="Per-segment reinsertion actions including reinserted, skipped, and review outcomes.",
            record_count=len(enriched_report.segments),
        )
        attention_segments_ref = ArtifactRef(
            path=attention_segments_path,
            media_type="application/jsonl",
            description="Subset of reinsertion actions that require manual attention because they were skipped or flagged for review.",
            record_count=sum(
                1 for record in enriched_report.segments if record.status != ReinsertionStatus.REINSERTED
            ),
        )
        outcome_report_ref = ArtifactRef(
            path=outcome_report_path,
            media_type="application/json",
            description="Machine-readable segment outcome report with explicit retry, review, and hard-block classifications.",
        )
        review_table_ref = ArtifactRef(
            path=review_table_path,
            media_type="text/csv",
            description="Human-readable CSV review table for every non-clean segment outcome.",
        )
        retry_attempts_ref = None
        retry_report_ref = None
        if retry_pass is not None:
            retry_attempts_ref = ArtifactRef(
                path=retry_attempts_path,
                media_type="application/jsonl",
                description="Per-attempt retry audit trail for retriable review segments.",
                record_count=len(retry_pass.retry_report.attempts),
            )
            retry_report_ref = ArtifactRef(
                path=retry_report_path,
                media_type="application/json",
                description="Bounded review-retry summary and audit report.",
            )
        report_ref = ArtifactRef(
            path=report_path,
            media_type="application/json",
            description="Reinsertion summary and audit report for the rebuilt DOCX package.",
        )

        status_counts = Counter(record.status for record in enriched_report.segments)
        return ReinsertionArtifact(
            doc_id=package.doc_id,
            artifact_dir=artifact_dir,
            updated_part_count=enriched_report.summary.updated_part_count,
            reinserted_segment_count=status_counts.get(ReinsertionStatus.REINSERTED, 0),
            skipped_segment_count=status_counts.get(ReinsertionStatus.SKIPPED, 0),
            review_segment_count=status_counts.get(ReinsertionStatus.REVIEW, 0),
            package_overlay=package_ref,
            segment_actions=segment_actions_ref,
            outcome_report=outcome_report_ref,
            review_table=review_table_ref,
            retry_attempts=retry_attempts_ref,
            retry_report=retry_report_ref,
            report=report_ref,
            files=[
                file_ref
                for file_ref in [
                    package_ref,
                    segment_actions_ref,
                    attention_segments_ref,
                    outcome_report_ref,
                    review_table_ref,
                    retry_attempts_ref,
                    retry_report_ref,
                    report_ref,
                ]
                if file_ref is not None
            ],
            metadata={
                "updated_part_names": enriched_report.summary.updated_part_names,
                "report_notes": enriched_report.summary.notes,
                "support_counts_by_level": enriched_report.summary.support_counts_by_level,
                "support_reason_counts": enriched_report.summary.support_reason_counts,
                "attention_segments_path": str(attention_segments_path),
                "attention_segment_count": attention_segments_ref.record_count,
                "segment_outcome_report_path": str(outcome_report_path),
                "segment_review_table_path": str(review_table_path),
                "outcome_counts": enriched_report.metadata.get("outcome_counts", {}),
                "reason_code_counts": enriched_report.metadata.get("reason_code_counts", {}),
                "recommended_action_counts": enriched_report.metadata.get("recommended_action_counts", {}),
                "problematic_segment_ids": enriched_report.metadata.get("problematic_segment_ids", []),
                "retriable_segment_ids": enriched_report.metadata.get("retriable_segment_ids", []),
                "retry_report_path": str(retry_report_path) if retry_pass is not None else None,
                "retry_attempts_path": str(retry_attempts_path) if retry_pass is not None else None,
                "retry_attempt_count": len(retry_pass.retry_report.attempts) if retry_pass is not None else 0,
                "recovered_segment_ids": enriched_report.metadata.get("recovered_segment_ids", []),
                "translation_request_id": enriched_report.metadata.get("translation_request_id"),
                "translation_provider_kind": enriched_report.metadata.get("translation_provider_kind"),
                "duplicate_translation_segment_ids": enriched_report.metadata.get(
                    "duplicate_translation_segment_ids",
                    [],
                ),
                "unused_translation_segment_ids": enriched_report.metadata.get(
                    "unused_translation_segment_ids",
                    [],
                ),
            },
        )

    def _resolve_package(self, context: StageContext):
        load_artifact = context.dependencies.get(StageName.LOAD_PACKAGE)
        source_docx = context.config.paths.source_docx
        if isinstance(load_artifact, PackageLoadArtifact) and load_artifact.package_snapshot is not None:
            source_docx = load_artifact.package_snapshot.path
        return PackageLoader().open(source_docx)

    def _resolve_extraction_items(
        self,
        context: StageContext,
        *,
        package,
    ) -> list[CandidateTextNode]:
        extraction_artifact = context.dependencies.get(StageName.EXTRACT_CONTENT)
        if isinstance(extraction_artifact, ExtractionArtifact) and extraction_artifact.nodes is not None:
            try:
                return [
                    CandidateTextNode.model_validate(record)
                    for record in read_jsonl(extraction_artifact.nodes.path)
                ]
            except FileNotFoundError as exc:
                raise PipelineError(
                    f"Extraction artifact file not found: {extraction_artifact.nodes.path}"
                ) from exc

        parts = PartDiscoveryService().relevant_parts(package)
        return list(CandidateNodeExtractor().extract(package=package, parts=parts).items)

    def _resolve_segments(
        self,
        context: StageContext,
        *,
        package,
        extraction_items: list[CandidateTextNode],
    ) -> list[Segment]:
        segmentation_artifact = context.dependencies.get(StageName.SEGMENT_PROTECT)
        if isinstance(segmentation_artifact, SegmentationArtifact) and segmentation_artifact.segments is not None:
            try:
                return [Segment.model_validate(record) for record in read_jsonl(segmentation_artifact.segments.path)]
            except FileNotFoundError as exc:
                raise PipelineError(
                    f"Segmentation artifact file not found: {segmentation_artifact.segments.path}"
                ) from exc

        return list(
            SegmentationService().segment(
                package=package,
                items=extraction_items,
                extraction_summary=None,
            ).segments
        )

    def _resolve_translation_result(self, context: StageContext) -> TranslationResult:
        translation_artifact = context.dependencies.get(StageName.TRANSLATE)
        if not isinstance(translation_artifact, TranslationArtifact) or translation_artifact.result is None:
            raise PipelineError(
                "Reinsertion requires a translation result artifact. Run the translate stage first or use rebuild-docx."
            )

        try:
            return TranslationResult.model_validate(read_json(translation_artifact.result.path))
        except FileNotFoundError as exc:
            raise PipelineError(
                f"Translation artifact file not found: {translation_artifact.result.path}"
            ) from exc

    def _resolve_translation_request(self, context: StageContext) -> TranslationRequest | None:
        translation_artifact = context.dependencies.get(StageName.TRANSLATE)
        if not isinstance(translation_artifact, TranslationArtifact) or translation_artifact.request is None:
            return None
        try:
            return TranslationRequest.model_validate(read_json(translation_artifact.request.path))
        except FileNotFoundError:
            return None
