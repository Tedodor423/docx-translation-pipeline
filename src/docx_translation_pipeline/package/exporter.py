from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from ..exceptions import PipelineError
from ..models import ExportReport, QAReport, ReinsertionReport

PARTIAL_SUPPORT_WARNING = (
    "Current support is strongest for plain paragraphs, tables, headers/footers, and footnotes/endnotes. "
    "Hyperlinks, bookmarks, fields, highlight semantics, and mixed formatting remain only partially supported."
)
UNSUPPORTED_FEATURE_WARNING = (
    "Text boxes, shape text, comments, and image-contained text remain unsupported and require manual review."
)


@dataclass(frozen=True, slots=True)
class ExportExecution:
    output_docx: Path | None
    report: ExportReport


class DocxExportService:
    def export(
        self,
        *,
        rebuilt_docx: Path,
        output_docx: Path,
        reinsertion_report: ReinsertionReport,
        qa_report: QAReport | None = None,
        source_docx: Path | None = None,
        source_entry_count: int | None = None,
    ) -> ExportExecution:
        rebuilt_docx = rebuilt_docx.resolve()
        output_docx = output_docx.resolve()
        if not rebuilt_docx.exists():
            raise FileNotFoundError(f"Rebuilt DOCX not found: {rebuilt_docx}")

        self._validate_docx_zip(rebuilt_docx)

        modified_parts = list(dict.fromkeys(reinsertion_report.summary.updated_part_names))
        modified_part_count = len(modified_parts)
        untouched_parts_count = max((source_entry_count or 0) - modified_part_count, 0)

        warnings: list[str] = [PARTIAL_SUPPORT_WARNING, UNSUPPORTED_FEATURE_WARNING]
        notes = list(reinsertion_report.summary.notes)

        acceptance_blocked = False
        release_ready = True
        support_counts_by_level = dict(reinsertion_report.summary.support_counts_by_level)
        support_reason_counts = dict(reinsertion_report.summary.support_reason_counts)
        if qa_report is not None:
            acceptance_blocked = bool(qa_report.metadata.get("acceptance_blocked", False))
            release_ready = not acceptance_blocked
            warnings.extend(qa_report.coverage.unsupported_areas)
            warnings.extend(qa_report.coverage.notes)
            notes.extend(qa_report.summary.notes)
            support_counts_by_level = dict(qa_report.summary.support_counts_by_level)
            support_reason_counts = dict(qa_report.summary.support_reason_counts)
            if acceptance_blocked:
                warnings.append(
                    "QA acceptance is currently blocked for this export. The DOCX can be written, "
                    "but it should not be treated as release-ready."
                )

        warnings = list(dict.fromkeys(item for item in warnings if item))
        notes = list(dict.fromkeys(item for item in notes if item))
        if support_counts_by_level.get("partially_supported", 0) > 0:
            warnings.append(
                "Partially supported structures were present in this run. Review the support reason counts and QA findings before release."
            )
        if support_counts_by_level.get("unsupported", 0) > 0:
            warnings.append(
                "Unsupported structures were detected in this run. Export completed conservatively, but operator review is mandatory."
            )
        warnings = list(dict.fromkeys(item for item in warnings if item))

        output_docx.parent.mkdir(parents=True, exist_ok=True)
        if rebuilt_docx != output_docx:
            shutil.copy2(rebuilt_docx, output_docx)
        self._validate_docx_zip(output_docx)

        report = ExportReport(
            doc_id=reinsertion_report.doc_id,
            source_docx=str(source_docx.resolve()) if source_docx is not None else reinsertion_report.source_docx,
            rebuilt_docx=str(rebuilt_docx),
            output_docx=str(output_docx),
            exported=True,
            release_ready=release_ready,
            acceptance_blocked=acceptance_blocked,
            modified_parts=modified_parts,
            modified_part_count=modified_part_count,
            untouched_parts_count=untouched_parts_count,
            skipped_segment_count=reinsertion_report.summary.skipped_segment_count,
            review_segment_count=reinsertion_report.summary.review_segment_count,
            support_counts_by_level=support_counts_by_level,
            support_reason_counts=support_reason_counts,
            warnings=warnings,
            notes=notes,
            metadata={
                "updated_part_names": modified_parts,
                "source_entry_count": source_entry_count,
                "qa_error_count": qa_report.summary.error_count if qa_report is not None else None,
                "qa_warning_count": qa_report.summary.warning_count if qa_report is not None else None,
                "translation_request_id": reinsertion_report.metadata.get("translation_request_id"),
                "translation_provider_kind": reinsertion_report.metadata.get("translation_provider_kind"),
                "duplicate_translation_segment_ids": reinsertion_report.metadata.get(
                    "duplicate_translation_segment_ids",
                    [],
                ),
                "unused_translation_segment_ids": reinsertion_report.metadata.get(
                    "unused_translation_segment_ids",
                    [],
                ),
            },
        )
        return ExportExecution(output_docx=output_docx, report=report)

    def _validate_docx_zip(self, path: Path) -> None:
        try:
            with ZipFile(path) as archive:
                corrupt_entry = archive.testzip()
                if corrupt_entry is not None:
                    raise PipelineError(f"DOCX ZIP integrity check failed for entry: {corrupt_entry}")
        except BadZipFile as exc:
            raise PipelineError(f"Invalid DOCX ZIP package: {path}") from exc
