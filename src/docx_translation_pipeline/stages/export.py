from __future__ import annotations

from ..core.enums import StageName
from ..exceptions import PipelineError
from ..models import (
    ArtifactRef,
    ExportArtifact,
    PackageLoadArtifact,
    QAReport,
    ReinsertionArtifact,
    ReinsertionReport,
    ValidationArtifact,
)
from ..package import DocxExportService, PackageLoader
from ..storage import document_directory, read_json, sha256_file, stage_directory, write_json
from .base import BaseStage, StageContext


class ExportStage(BaseStage):
    name = StageName.EXPORT
    dependencies = (StageName.LOAD_PACKAGE, StageName.REINSERT, StageName.VALIDATE)
    description = "Finalize the rebuilt DOCX package and emit an explicit export report."

    def run(self, context: StageContext) -> ExportArtifact:
        source_docx, source_entry_count, doc_id = self._resolve_source_package_info(context)
        rebuilt_docx, reinsertion_report = self._resolve_reinsertion_outputs(context)
        qa_report = self._resolve_validation_report(context)

        context.run_manifest.doc_id = doc_id

        document_dir = document_directory(context.working_dir, doc_id)
        artifact_dir = stage_directory(document_dir, 9, self.name)
        artifact_dir.mkdir(parents=True, exist_ok=True)

        output_docx = context.config.paths.output_dir / f"{source_docx.stem}.{context.config.project.target_language}.docx"
        execution = DocxExportService().export(
            rebuilt_docx=rebuilt_docx,
            output_docx=output_docx,
            reinsertion_report=reinsertion_report,
            qa_report=qa_report,
            source_docx=source_docx,
            source_entry_count=source_entry_count,
        )

        report_path = artifact_dir / "export_report.json"
        write_json(report_path, execution.report)

        output_ref = ArtifactRef(
            path=execution.output_docx,
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            description="Final exported DOCX package promoted from the rebuilt reinsertion output.",
            sha256=sha256_file(execution.output_docx),
        )
        report_ref = ArtifactRef(
            path=report_path,
            media_type="application/json",
            description="Final export report listing output path, modified parts, untouched package count, and current support warnings.",
        )

        return ExportArtifact(
            doc_id=doc_id,
            artifact_dir=artifact_dir,
            modified_part_count=execution.report.modified_part_count,
            untouched_parts_count=execution.report.untouched_parts_count,
            acceptance_blocked=execution.report.acceptance_blocked,
            release_ready=execution.report.release_ready,
            output_docx=execution.output_docx,
            output_docx_sha256=output_ref.sha256,
            report=report_ref,
            files=[output_ref, report_ref],
            metadata={
                "modified_parts": execution.report.modified_parts,
                "skipped_segment_count": execution.report.skipped_segment_count,
                "review_segment_count": execution.report.review_segment_count,
                "support_counts_by_level": execution.report.support_counts_by_level,
                "support_reason_counts": execution.report.support_reason_counts,
                "warnings": execution.report.warnings,
                "notes": execution.report.notes,
                "release_ready": execution.report.release_ready,
            },
        )

    def _resolve_source_package_info(self, context: StageContext) -> tuple:
        load_artifact = context.dependencies.get(StageName.LOAD_PACKAGE)
        if isinstance(load_artifact, PackageLoadArtifact) and load_artifact.package_snapshot is not None:
            source_docx = load_artifact.package_snapshot.path
            entry_count = load_artifact.entry_count
            doc_id = load_artifact.doc_id
            if doc_id is None:
                package = PackageLoader().open(source_docx)
                return source_docx, entry_count or package.entry_count, package.doc_id
            return source_docx, entry_count, doc_id

        package = PackageLoader().open(context.config.paths.source_docx)
        return package.source_path, package.entry_count, package.doc_id

    def _resolve_reinsertion_outputs(self, context: StageContext) -> tuple:
        reinsertion_artifact = context.dependencies.get(StageName.REINSERT)
        if not isinstance(reinsertion_artifact, ReinsertionArtifact):
            raise PipelineError("Export requires the reinsertion artifact.")
        if reinsertion_artifact.package_overlay is None or reinsertion_artifact.report is None:
            raise PipelineError("Export requires both the rebuilt DOCX package and reinsertion report.")

        try:
            report = ReinsertionReport.model_validate(read_json(reinsertion_artifact.report.path))
        except FileNotFoundError as exc:
            raise PipelineError(f"Reinsertion report file not found: {reinsertion_artifact.report.path}") from exc
        return reinsertion_artifact.package_overlay.path, report

    def _resolve_validation_report(self, context: StageContext) -> QAReport:
        validation_artifact = context.dependencies.get(StageName.VALIDATE)
        if not isinstance(validation_artifact, ValidationArtifact) or validation_artifact.report is None:
            raise PipelineError("Export requires the validation artifact and QA report.")
        try:
            return QAReport.model_validate(read_json(validation_artifact.report.path))
        except FileNotFoundError as exc:
            raise PipelineError(f"Validation report file not found: {validation_artifact.report.path}") from exc
