from __future__ import annotations

from ..core.enums import StageName
from ..exceptions import PipelineError
from ..models import (
    ArtifactRef,
    CandidateTextNode,
    ExtractionArtifact,
    PackageLoadArtifact,
    ReinsertionArtifact,
    ReinsertionReport,
    Segment,
    SegmentationArtifact,
    TranslationArtifact,
    TranslationResult,
    ValidationArtifact,
)
from ..package import PackageLoader
from ..qa import PipelineQAValidator
from ..storage import document_directory, read_json, read_jsonl, stage_directory, write_json, write_jsonl
from ..text import TerminologyResourceLoader
from .base import BaseStage, StageContext


class ValidateStage(BaseStage):
    name = StageName.VALIDATE
    dependencies = (
        StageName.LOAD_PACKAGE,
        StageName.EXTRACT_CONTENT,
        StageName.SEGMENT_PROTECT,
        StageName.TRANSLATE,
        StageName.REINSERT,
    )
    description = "Run structural, linguistic, and consistency QA checks over the translated DOCX package."

    def run(self, context: StageContext) -> ValidationArtifact:
        source_package = self._resolve_source_package(context)
        context.run_manifest.doc_id = source_package.doc_id

        extraction_items = self._resolve_extraction_items(context)
        segments = self._resolve_segments(context)
        translation_result = self._resolve_translation_result(context)
        translated_docx, reinsertion_report = self._resolve_reinsertion_outputs(context)

        terminology_resources = TerminologyResourceLoader().load(
            glossary_files=context.config.terminology.all_glossary_files(),
            protected_pattern_files=context.config.protection.all_pattern_files(),
            protected_term_files=context.config.protection.all_protected_term_files(),
            abbreviation_files=context.config.terminology.all_abbreviation_files(),
        )
        execution = PipelineQAValidator().validate(
            source_package=source_package,
            extraction_items=extraction_items,
            segments=segments,
            translation_result=translation_result,
            translated_docx=translated_docx,
            terminology_resources=terminology_resources,
            reinsertion_report=reinsertion_report,
            source_language=context.config.project.source_language,
            target_language=context.config.project.target_language,
        )

        document_dir = document_directory(context.working_dir, source_package.doc_id)
        artifact_dir = stage_directory(document_dir, 8, self.name)
        artifact_dir.mkdir(parents=True, exist_ok=True)

        report_path = artifact_dir / "qa_report.json"
        issues_path = artifact_dir / "issues.jsonl"
        summary_path = artifact_dir / "summary.txt"

        write_json(report_path, execution.report)
        write_jsonl(issues_path, execution.report.issues)
        summary_path.write_text(execution.summary_text, encoding="utf-8")

        report_ref = ArtifactRef(
            path=report_path,
            media_type="application/json",
            description="Machine-readable QA report covering parity, token integrity, terminology, protected identifiers, numeric integrity, and package validity.",
        )
        issues_ref = ArtifactRef(
            path=issues_path,
            media_type="application/jsonl",
            description="Flat issue list for QA findings at segment, part, and package level.",
            record_count=len(execution.report.issues),
        )
        summary_ref = ArtifactRef(
            path=summary_path,
            media_type="text/plain",
            description="Human-readable QA summary for operator review.",
        )

        error_count = execution.report.summary.error_count
        warning_count = execution.report.summary.warning_count
        info_count = execution.report.summary.info_count
        return ValidationArtifact(
            doc_id=source_package.doc_id,
            artifact_dir=artifact_dir,
            issue_count=len(execution.report.issues),
            error_count=error_count,
            warning_count=warning_count,
            info_count=info_count,
            report=report_ref,
            issues=issues_ref,
            summary_text=summary_ref,
            files=[report_ref, issues_ref, summary_ref],
            metadata={
                "fail_on_error": context.config.qa.fail_on_error,
                "acceptance_blocked": bool(context.config.qa.fail_on_error and error_count > 0),
                "checked_segment_count": execution.report.summary.checked_segment_count,
                "needs_review_segment_count": execution.report.summary.needs_review_segment_count,
                "support_counts_by_level": execution.report.summary.support_counts_by_level,
                "support_reason_counts": execution.report.summary.support_reason_counts,
                "coverage_notes": execution.report.coverage.notes,
                "unsupported_areas": execution.report.coverage.unsupported_areas,
            },
        )

    def _resolve_source_package(self, context: StageContext):
        load_artifact = context.dependencies.get(StageName.LOAD_PACKAGE)
        source_docx = context.config.paths.source_docx
        if isinstance(load_artifact, PackageLoadArtifact) and load_artifact.package_snapshot is not None:
            source_docx = load_artifact.package_snapshot.path
        return PackageLoader().open(source_docx)

    def _resolve_extraction_items(self, context: StageContext) -> list[CandidateTextNode]:
        extraction_artifact = context.dependencies.get(StageName.EXTRACT_CONTENT)
        if not isinstance(extraction_artifact, ExtractionArtifact) or extraction_artifact.nodes is None:
            raise PipelineError("QA validation requires the extraction artifact with candidate nodes.")
        try:
            return [CandidateTextNode.model_validate(record) for record in read_jsonl(extraction_artifact.nodes.path)]
        except FileNotFoundError as exc:
            raise PipelineError(f"Extraction artifact file not found: {extraction_artifact.nodes.path}") from exc

    def _resolve_segments(self, context: StageContext) -> list[Segment]:
        segmentation_artifact = context.dependencies.get(StageName.SEGMENT_PROTECT)
        if not isinstance(segmentation_artifact, SegmentationArtifact) or segmentation_artifact.segments is None:
            raise PipelineError("QA validation requires the segmentation artifact with logical segments.")
        try:
            return [Segment.model_validate(record) for record in read_jsonl(segmentation_artifact.segments.path)]
        except FileNotFoundError as exc:
            raise PipelineError(f"Segmentation artifact file not found: {segmentation_artifact.segments.path}") from exc

    def _resolve_translation_result(self, context: StageContext) -> TranslationResult:
        translation_artifact = context.dependencies.get(StageName.TRANSLATE)
        if not isinstance(translation_artifact, TranslationArtifact) or translation_artifact.result is None:
            raise PipelineError("QA validation requires the translation result artifact.")
        try:
            return TranslationResult.model_validate(read_json(translation_artifact.result.path))
        except FileNotFoundError as exc:
            raise PipelineError(f"Translation artifact file not found: {translation_artifact.result.path}") from exc

    def _resolve_reinsertion_outputs(
        self,
        context: StageContext,
    ) -> tuple[Path, ReinsertionReport]:
        reinsertion_artifact = context.dependencies.get(StageName.REINSERT)
        if not isinstance(reinsertion_artifact, ReinsertionArtifact):
            raise PipelineError("QA validation requires the reinsertion artifact.")
        if reinsertion_artifact.package_overlay is None:
            raise PipelineError("QA validation requires the rebuilt DOCX package from reinsertion.")
        if reinsertion_artifact.report is None:
            raise PipelineError("QA validation requires the reinsertion report artifact.")

        try:
            report = ReinsertionReport.model_validate(read_json(reinsertion_artifact.report.path))
        except FileNotFoundError as exc:
            raise PipelineError(f"Reinsertion report file not found: {reinsertion_artifact.report.path}") from exc
        return reinsertion_artifact.package_overlay.path, report
