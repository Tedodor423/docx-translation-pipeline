from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence
from zipfile import BadZipFile, ZipFile

import regex

from ..core import SUPPORT_MATRIX
from ..core.enums import IssueSeverity, ReinsertionStatus
from ..exceptions import PipelineError
from ..models import (
    CandidateTextNode,
    QACoverage,
    QAIssue,
    QAReport,
    QASummary,
    ReinsertionReport,
    Segment,
    TerminologyResources,
    TranslationResult,
    TranslationResultItem,
)
from ..ooxml import WORDPROCESSINGML_NAMESPACE, parse_xml_bytes, resolve_tree_path, run_is_hidden
from ..package import LoadedDocxPackage, PackageLoader
from ..providers.tokens import PLACEHOLDER_PATTERN, extract_placeholder_tokens
from ..storage import stable_identifier
from ..text import ContextBuilderService

LOGGER = logging.getLogger(__name__)

PROTECTED_LITERAL_SET = frozenset(
    {
        "HV13.1",
        "HV11.1",
        "VV12.1",
        "VV11.1",
        "-B750",
        "-S105",
        "-A209",
        "-U5",
        "P001",
        "P002",
        "AC",
        "DC",
        "Wi-Fi",
        "CAN",
        "ADD",
        "ETCS",
        "GPS",
        "HVAC",
    }
)

SKIPPED_CONTEXT_NAMES = {"txbxContent", "sdt", "sdtContent"}
NUMBER_PATTERN = regex.compile(r"(?<![\p{L}_])[-+]?\d+(?:[.,]\d+)?(?:/\d+)?")
NUMBER_UNIT_PATTERN = regex.compile(
    r"(?<![\p{L}_])(?P<number>[-+]?\d+(?:[.,]\d+)?)\s*(?P<unit>%|°C|°F|kV|V|A|mA|Hz|kHz|MHz|GHz|mm|cm|m|km|km/h|kg|g|s|min|h|ms|bar|Pa|kPa|MPa|Nm|N|W|kW|MW|kWh|MWh|l|L|ml|Ω|Ω|ohm|Ohm|µm|μm|ppm|[°µμΩΩ/%\p{L}]{1,8}(?:/[°µμΩΩ%\p{L}]{1,8})?)"
)
LOWERCASE_LETTER_PATTERN = regex.compile(r"\p{Ll}")
WHITESPACE_PATTERN = regex.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class QAExecution:
    report: QAReport
    summary_text: str


class PipelineQAValidator:
    """Run deterministic and heuristic QA checks over translated DOCX outputs."""

    def __init__(self, *, logger: logging.Logger | None = None) -> None:
        self._logger = logger or LOGGER

    def validate(
        self,
        *,
        source_package: LoadedDocxPackage,
        extraction_items: Sequence[CandidateTextNode],
        segments: Sequence[Segment],
        translation_result: TranslationResult,
        translated_docx: Path,
        terminology_resources: TerminologyResources | None = None,
        reinsertion_report: ReinsertionReport | None = None,
        source_language: str = "cs",
        target_language: str = "bg",
    ) -> QAExecution:
        translated_docx = translated_docx.resolve()
        if not translated_docx.exists():
            raise PipelineError(f"Translated DOCX file not found: {translated_docx}")
        if translated_docx.suffix.lower() != ".docx":
            raise PipelineError(f"QA validation expects a .docx file, got: {translated_docx}")

        resources = terminology_resources or TerminologyResources()
        context_packages = ContextBuilderService().build(
            segments=segments,
            resources=resources,
            source_language=source_language,
            target_language=target_language,
        ).items
        context_by_segment = {package.segment_id: package for package in context_packages}
        item_by_id = {item.item_id: item for item in extraction_items}

        issues: list[QAIssue] = []
        review_segment_ids: set[str] = set()
        support_reason_counter: Counter[str] = Counter()
        support_level_counter: Counter[str] = Counter()

        translation_by_segment, duplicate_translation_ids = self._translation_index(translation_result)
        issues.extend(
            self._translation_level_issues(
                doc_id=source_package.doc_id,
                translation_result=translation_result,
                translation_by_segment=translation_by_segment,
                duplicate_translation_ids=duplicate_translation_ids,
                segments=segments,
                item_by_id=item_by_id,
            )
        )
        issues.extend(
            self._mapping_issues(
                doc_id=source_package.doc_id,
                extraction_items=extraction_items,
                segments=segments,
                item_by_id=item_by_id,
            )
        )

        package_issues, translated_package = self._validate_translated_package(
            source_package=source_package,
            translated_docx=translated_docx,
        )
        issues.extend(package_issues)

        final_block_text_by_segment: dict[str, str] = {}
        block_resolution_failures: set[str] = set()
        if translated_package is not None:
            final_block_text_by_segment, block_resolution_failures = self._collect_final_block_texts(
                translated_package=translated_package,
                segments=segments,
            )

        reinsertion_by_segment = {}
        if reinsertion_report is not None:
            reinsertion_by_segment = {
                record.segment_id: record
                for record in reinsertion_report.segments
            }

        missing_translation_count = 0
        skipped_reinsertion_count = (
            reinsertion_report.summary.skipped_segment_count if reinsertion_report is not None else 0
        )
        review_reinsertion_count = (
            reinsertion_report.summary.review_segment_count if reinsertion_report is not None else 0
        )

        for segment in segments:
            anchor = self._segment_anchor(segment, item_by_id)
            translation_item = translation_by_segment.get(segment.segment_id)
            context_package = context_by_segment.get(segment.segment_id)
            reinsertion_record = reinsertion_by_segment.get(segment.segment_id)
            final_block_text = final_block_text_by_segment.get(segment.segment_id)
            effective_support_reasons = list(segment.support_reasons)
            if (
                reinsertion_record is not None
                and reinsertion_record.reason in SUPPORT_MATRIX
                and reinsertion_record.reason not in effective_support_reasons
            ):
                effective_support_reasons.append(reinsertion_record.reason)

            support_reason_counter.update(effective_support_reasons)
            support_level_value = segment.support_level.value
            if any(reason.startswith("unsupported_") for reason in effective_support_reasons):
                support_level_value = "unsupported"
            elif any(reason == "mixed_formatting_risk" for reason in effective_support_reasons):
                support_level_value = "partially_supported"
            support_level_counter.update([support_level_value])

            if segment.requires_review:
                review_segment_ids.add(segment.segment_id)
                issues.append(
                    self._issue(
                        doc_id=source_package.doc_id,
                        code="review.segment_flagged_upstream",
                        check_name="needs_review_aggregation",
                        severity=IssueSeverity.WARNING,
                        heuristic=False,
                        message="Segment was already flagged for manual review before QA validation.",
                        segment=segment,
                        anchor=anchor,
                        metadata={"warnings": list(segment.warnings)},
                    )
                )

            issues.extend(
                self._support_boundary_issues(
                    doc_id=source_package.doc_id,
                    segment=segment,
                    anchor=anchor,
                    effective_support_reasons=effective_support_reasons,
                )
            )

            if translation_item is not None:
                if translation_item.needs_review:
                    review_segment_ids.add(segment.segment_id)
                    issues.append(
                        self._issue(
                            doc_id=source_package.doc_id,
                            code="review.translation_flagged",
                            check_name="needs_review_aggregation",
                            severity=IssueSeverity.WARNING,
                            heuristic=False,
                            message="Translation result was marked as needing review.",
                            segment=segment,
                            anchor=anchor,
                        )
                    )

                for translation_issue in translation_item.issues:
                    if translation_issue.severity != IssueSeverity.INFO:
                        review_segment_ids.add(segment.segment_id)
                    issues.append(
                        self._issue(
                            doc_id=source_package.doc_id,
                            code=f"translation_result.{translation_issue.code}",
                            check_name="translation_result_issue",
                            severity=translation_issue.severity,
                            heuristic=False,
                            message=translation_issue.message,
                            segment=segment,
                            anchor=anchor,
                            metadata=dict(translation_issue.metadata),
                        )
                    )

            if segment.is_translatable:
                if translation_item is None:
                    missing_translation_count += 1
                    review_segment_ids.add(segment.segment_id)
                    issues.append(
                        self._issue(
                            doc_id=source_package.doc_id,
                            code="translation.missing_result",
                            check_name="segment_parity",
                            severity=IssueSeverity.ERROR,
                            heuristic=False,
                            message="No translation result item was found for a translatable segment.",
                            segment=segment,
                            anchor=anchor,
                        )
                    )
                    continue

                if not translation_item.translation.strip():
                    missing_translation_count += 1
                    review_segment_ids.add(segment.segment_id)
                    issues.append(
                        self._issue(
                            doc_id=source_package.doc_id,
                            code="translation.empty",
                            check_name="missing_translation",
                            severity=IssueSeverity.ERROR,
                            heuristic=False,
                            message="Translation text is empty for a translatable segment.",
                            segment=segment,
                            anchor=anchor,
                        )
                    )

            if translation_item is not None:
                issues.extend(
                    self._token_integrity_issues(
                        doc_id=source_package.doc_id,
                        segment=segment,
                        translation_item=translation_item,
                        anchor=anchor,
                    )
                )

            if reinsertion_record is not None:
                if reinsertion_record.status == ReinsertionStatus.SKIPPED:
                    review_segment_ids.add(segment.segment_id)
                    issues.append(
                        self._issue(
                            doc_id=source_package.doc_id,
                            code="reinsertion.segment_skipped",
                            check_name="needs_review_aggregation",
                            severity=IssueSeverity.ERROR if segment.is_translatable else IssueSeverity.WARNING,
                            heuristic=False,
                            message=f"Segment was skipped during reinsertion: {reinsertion_record.reason}.",
                            segment=segment,
                            anchor=anchor,
                            metadata={"reinsertion_reason": reinsertion_record.reason},
                        )
                    )
                elif reinsertion_record.status == ReinsertionStatus.REVIEW:
                    review_segment_ids.add(segment.segment_id)
                    issues.append(
                        self._issue(
                            doc_id=source_package.doc_id,
                            code="reinsertion.segment_review",
                            check_name="needs_review_aggregation",
                            severity=IssueSeverity.WARNING,
                            heuristic=False,
                            message=f"Segment was routed to manual review during reinsertion: {reinsertion_record.reason}.",
                            segment=segment,
                            anchor=anchor,
                            metadata={"reinsertion_reason": reinsertion_record.reason},
                        )
                    )

            if translated_package is not None and segment.segment_id in block_resolution_failures:
                review_segment_ids.add(segment.segment_id)
                issues.append(
                    self._issue(
                        doc_id=source_package.doc_id,
                        code="xml.segment_block_unresolved",
                        check_name="package_xml_validity",
                        severity=IssueSeverity.WARNING,
                        heuristic=False,
                        message="Stored block path could not be resolved in the rebuilt DOCX package.",
                        segment=segment,
                        anchor=anchor,
                    )
                )

            comparison_text = final_block_text
            comparison_scope = "final_visible_text"
            if comparison_text is None and translation_item is not None:
                comparison_text = translation_item.translation
                comparison_scope = "translation_result"

            if translation_item is not None:
                issues.extend(
                    self._translation_anomaly_issues(
                        doc_id=source_package.doc_id,
                        segment=segment,
                        translation_item=translation_item,
                        anchor=anchor,
                    )
                )

            if comparison_text is not None and context_package is not None:
                issues.extend(
                    self._protected_string_issues(
                        doc_id=source_package.doc_id,
                        segment=segment,
                        context_package=context_package,
                        comparison_text=comparison_text,
                        comparison_scope=comparison_scope,
                        anchor=anchor,
                    )
                )
                issues.extend(
                    self._terminology_issues(
                        doc_id=source_package.doc_id,
                        segment=segment,
                        context_package=context_package,
                        comparison_text=comparison_text,
                        comparison_scope=comparison_scope,
                        anchor=anchor,
                    )
                )
                issues.extend(
                    self._numeric_integrity_issues(
                        doc_id=source_package.doc_id,
                        segment=segment,
                        comparison_text=comparison_text,
                        comparison_scope=comparison_scope,
                        anchor=anchor,
                    )
                )

        for issue in issues:
            if issue.segment_id is not None:
                review_segment_ids.add(issue.segment_id)

        summary = self._build_summary(
            issues=issues,
            segments=segments,
            translation_result=translation_result,
            missing_translation_count=missing_translation_count,
            skipped_reinsertion_count=skipped_reinsertion_count,
            review_reinsertion_count=review_reinsertion_count,
            needs_review_segment_count=len(review_segment_ids),
            translated_package_available=translated_package is not None,
            support_counts_by_level=dict(sorted(support_level_counter.items())),
            support_reason_counts=dict(sorted(support_reason_counter.items())),
        )
        coverage = self._coverage(translated_package_available=translated_package is not None)
        report = QAReport(
            doc_id=source_package.doc_id,
            source_docx=str(source_package.source_path),
            translated_docx=str(translated_docx),
            summary=summary,
            coverage=coverage,
            issues=sorted(
                issues,
                key=lambda issue: (
                    0 if issue.severity == IssueSeverity.ERROR else 1 if issue.severity == IssueSeverity.WARNING else 2,
                    issue.check_name,
                    issue.segment_id or "",
                    issue.code,
                ),
            ),
            metadata={
                "source_language": source_language,
                "target_language": target_language,
                "source_extraction_item_count": len(extraction_items),
                "source_segment_count": len(segments),
                "translation_segment_count": len(translation_result.items),
                "translation_request_id": translation_result.request_id,
                "translation_provider_kind": translation_result.provider_kind.value,
                "translation_dry_run": translation_result.dry_run,
                "translation_doc_id": translation_result.metadata.get("doc_id"),
                "translation_doc_id_matches_source": translation_result.metadata.get("doc_id") == source_package.doc_id
                if translation_result.metadata.get("doc_id") is not None
                else None,
                "reinsert_report_available": reinsertion_report is not None,
                "translated_package_reopened": translated_package is not None,
                "manual_review_segment_ids": sorted(review_segment_ids),
            },
        )
        summary_text = self._summary_text(report)
        self._logger.info(
            "QA validation completed with %d issue(s): %d error(s), %d warning(s), %d info.",
            report.summary.issue_count,
            report.summary.error_count,
            report.summary.warning_count,
            report.summary.info_count,
        )
        return QAExecution(report=report, summary_text=summary_text)

    def _translation_index(
        self,
        translation_result: TranslationResult,
    ) -> tuple[dict[str, TranslationResultItem], set[str]]:
        translation_by_segment: dict[str, TranslationResultItem] = {}
        duplicate_translation_ids: set[str] = set()
        for item in translation_result.items:
            if item.segment_id in translation_by_segment:
                duplicate_translation_ids.add(item.segment_id)
            translation_by_segment[item.segment_id] = item
        return translation_by_segment, duplicate_translation_ids

    def _translation_level_issues(
        self,
        *,
        doc_id: str,
        translation_result: TranslationResult,
        translation_by_segment: dict[str, TranslationResultItem],
        duplicate_translation_ids: set[str],
        segments: Sequence[Segment],
        item_by_id: dict[str, CandidateTextNode],
    ) -> list[QAIssue]:
        issues: list[QAIssue] = []
        segment_ids = {segment.segment_id for segment in segments}

        translation_doc_id = translation_result.metadata.get("doc_id")
        if translation_doc_id is not None and str(translation_doc_id) != doc_id:
            issues.append(
                self._issue(
                    doc_id=doc_id,
                    code="translation.doc_id_mismatch",
                    check_name="segment_parity",
                    severity=IssueSeverity.ERROR,
                    heuristic=False,
                    message="Translation result metadata doc_id does not match the source DOCX package.",
                    metadata={"translation_doc_id": translation_doc_id, "source_doc_id": doc_id},
                )
            )

        for segment_id in sorted(duplicate_translation_ids):
            segment = next((candidate for candidate in segments if candidate.segment_id == segment_id), None)
            issues.append(
                self._issue(
                    doc_id=doc_id,
                    code="translation.duplicate_result_item",
                    check_name="segment_parity",
                    severity=IssueSeverity.ERROR,
                    heuristic=False,
                    message="Multiple translation result items were found for the same segment.",
                    segment=segment,
                    anchor=self._segment_anchor(segment, item_by_id) if segment is not None else None,
                )
            )

        unexpected_segment_ids = sorted(set(translation_by_segment).difference(segment_ids))
        for segment_id in unexpected_segment_ids:
            issues.append(
                self._issue(
                    doc_id=doc_id,
                    code="translation.unexpected_segment_id",
                    check_name="segment_parity",
                    severity=IssueSeverity.ERROR,
                    heuristic=False,
                    message="Translation result contains a segment_id that does not exist in the logical segment set.",
                    segment_id=segment_id,
                    metadata={"segment_id": segment_id},
                )
            )

        return issues

    def _mapping_issues(
        self,
        *,
        doc_id: str,
        extraction_items: Sequence[CandidateTextNode],
        segments: Sequence[Segment],
        item_by_id: dict[str, CandidateTextNode],
    ) -> list[QAIssue]:
        issues: list[QAIssue] = []
        source_item_usage = Counter(
            item_id
            for segment in segments
            for item_id in segment.source_item_ids
        )
        extraction_item_ids = {item.item_id for item in extraction_items}

        for segment in segments:
            anchor = self._segment_anchor(segment, item_by_id)
            if not segment.source_item_ids:
                issues.append(
                    self._issue(
                        doc_id=doc_id,
                        code="mapping.segment_missing_source_items",
                        check_name="segment_parity",
                        severity=IssueSeverity.ERROR,
                        heuristic=False,
                        message="Segment has no source item references for reinsertion traceability.",
                        segment=segment,
                        anchor=anchor,
                    )
                )
            missing_source_item_ids = [
                item_id for item_id in segment.source_item_ids if item_id not in extraction_item_ids
            ]
            if missing_source_item_ids:
                issues.append(
                    self._issue(
                        doc_id=doc_id,
                        code="mapping.source_item_not_found",
                        check_name="segment_parity",
                        severity=IssueSeverity.ERROR,
                        heuristic=False,
                        message="Segment references extraction item IDs that are not present in the extraction artifact set.",
                        segment=segment,
                        anchor=anchor,
                        metadata={"missing_source_item_ids": missing_source_item_ids},
                    )
                )
            if segment.block_xml_path is None:
                issues.append(
                    self._issue(
                        doc_id=doc_id,
                        code="mapping.segment_missing_block_path",
                        check_name="segment_parity",
                        severity=IssueSeverity.ERROR,
                        heuristic=False,
                        message="Segment has no stored block XML path for safe reinsertion or final-text validation.",
                        segment=segment,
                        anchor=anchor,
                    )
                )

        reused_source_items = sorted(item_id for item_id, count in source_item_usage.items() if count > 1)
        if reused_source_items:
            issues.append(
                self._issue(
                    doc_id=doc_id,
                    code="mapping.source_item_reused_across_segments",
                    check_name="segment_parity",
                    severity=IssueSeverity.ERROR,
                    heuristic=False,
                    message="At least one extracted source item is referenced by multiple logical segments.",
                    metadata={"source_item_ids": reused_source_items},
                )
            )

        unmapped_item_ids = sorted(extraction_item_ids.difference(source_item_usage))
        if unmapped_item_ids:
            issues.append(
                self._issue(
                    doc_id=doc_id,
                    code="mapping.extraction_item_unmapped",
                    check_name="segment_parity",
                    severity=IssueSeverity.ERROR,
                    heuristic=False,
                    message="At least one extracted candidate node is not referenced by any logical segment.",
                    metadata={"source_item_ids": unmapped_item_ids},
                )
            )

        return issues

    def _validate_translated_package(
        self,
        *,
        source_package: LoadedDocxPackage,
        translated_docx: Path,
    ) -> tuple[list[QAIssue], LoadedDocxPackage | None]:
        issues: list[QAIssue] = []
        fatal_structure_error = False
        source_entry_names = {part.part_name.lstrip("/") for part in source_package.parts}

        try:
            with ZipFile(translated_docx, mode="r") as archive:
                corrupt_entry = archive.testzip()
                if corrupt_entry is not None:
                    fatal_structure_error = True
                    issues.append(
                        self._issue(
                            doc_id=source_package.doc_id,
                            code="package.zip_integrity_failed",
                            check_name="package_xml_validity",
                            severity=IssueSeverity.ERROR,
                            heuristic=False,
                            message=f"Translated DOCX ZIP integrity check failed at entry: {corrupt_entry}.",
                        )
                    )

                translated_entry_names = {name.lstrip("/") for name in archive.namelist()}
                missing_entries = sorted(source_entry_names.difference(translated_entry_names))
                extra_entries = sorted(translated_entry_names.difference(source_entry_names))
                if missing_entries:
                    fatal_structure_error = True
                    issues.append(
                        self._issue(
                            doc_id=source_package.doc_id,
                            code="package.missing_entries",
                            check_name="package_xml_validity",
                            severity=IssueSeverity.ERROR,
                            heuristic=False,
                            message="Translated DOCX package is missing one or more entries from the source package.",
                            metadata={"missing_entries": missing_entries},
                        )
                    )
                if extra_entries:
                    issues.append(
                        self._issue(
                            doc_id=source_package.doc_id,
                            code="package.extra_entries",
                            check_name="package_xml_validity",
                            severity=IssueSeverity.WARNING,
                            heuristic=False,
                            message="Translated DOCX package contains extra entries that were not present in the source package.",
                            metadata={"extra_entries": extra_entries},
                        )
                    )

                for source_part in source_package.parts:
                    if not source_part.is_xml:
                        continue
                    translated_part_name = source_part.part_name.lstrip("/")
                    if translated_part_name not in translated_entry_names:
                        continue
                    try:
                        translated_bytes = archive.read(translated_part_name)
                    except KeyError:
                        continue
                    try:
                        translated_root = parse_xml_bytes(translated_bytes)
                    except Exception as exc:
                        fatal_structure_error = True
                        issues.append(
                            self._issue(
                                doc_id=source_package.doc_id,
                                code="xml.part_parse_failed",
                                check_name="package_xml_validity",
                                severity=IssueSeverity.ERROR,
                                heuristic=False,
                                message=f"Translated OOXML part could not be parsed as XML: {translated_part_name}.",
                                part_name=translated_part_name,
                                metadata={"error": str(exc)},
                            )
                        )
                        continue

                    translated_root_tag = getattr(translated_root, "tag", None)
                    if source_part.root_tag and translated_root_tag != source_part.root_tag:
                        fatal_structure_error = True
                        issues.append(
                            self._issue(
                                doc_id=source_package.doc_id,
                                code="xml.root_tag_changed",
                                check_name="package_xml_validity",
                                severity=IssueSeverity.ERROR,
                                heuristic=False,
                                message=f"Translated OOXML part root tag changed unexpectedly for {translated_part_name}.",
                                part_name=translated_part_name,
                                metadata={
                                    "source_root_tag": source_part.root_tag,
                                    "translated_root_tag": translated_root_tag,
                                },
                            )
                        )
        except BadZipFile as exc:
            fatal_structure_error = True
            issues.append(
                self._issue(
                    doc_id=source_package.doc_id,
                    code="package.not_a_valid_zip",
                    check_name="package_xml_validity",
                    severity=IssueSeverity.ERROR,
                    heuristic=False,
                    message="Translated DOCX is not a valid ZIP package.",
                    metadata={"error": str(exc)},
                )
            )

        if fatal_structure_error:
            return issues, None

        try:
            translated_package = PackageLoader().open(translated_docx)
        except Exception as exc:
            issues.append(
                self._issue(
                    doc_id=source_package.doc_id,
                    code="package.reopen_failed",
                    check_name="package_xml_validity",
                    severity=IssueSeverity.ERROR,
                    heuristic=False,
                    message="Translated DOCX could not be reopened through the package loader after structural checks.",
                    metadata={"error": str(exc)},
                )
            )
            return issues, None

        return issues, translated_package

    def _collect_final_block_texts(
        self,
        *,
        translated_package: LoadedDocxPackage,
        segments: Sequence[Segment],
    ) -> tuple[dict[str, str], set[str]]:
        part_roots: dict[str, object] = {}
        texts: dict[str, str] = {}
        resolution_failures: set[str] = set()

        for segment in segments:
            if segment.block_xml_path is None:
                continue
            try:
                part_root = part_roots.get(segment.part_name)
                if part_root is None:
                    part_root = translated_package.read_xml_root(segment.part_name)
                    part_roots[segment.part_name] = part_root
            except Exception:
                resolution_failures.add(segment.segment_id)
                continue

            block_element = resolve_tree_path(part_root, segment.block_xml_path)
            if block_element is None:
                resolution_failures.add(segment.segment_id)
                continue
            texts[segment.segment_id] = self._visible_block_text(block_element)

        return texts, resolution_failures

    def _visible_block_text(self, block_element: object) -> str:
        from ..ooxml.xml import require_lxml

        etree_module = require_lxml()
        parts: list[str] = []

        for _event, element in etree_module.iterwalk(block_element, events=("start",)):
            tag = getattr(element, "tag", None)
            if not isinstance(tag, str) or not tag.startswith("{"):
                continue

            local_name = tag.rsplit("}", 1)[1]
            if local_name in SKIPPED_CONTEXT_NAMES or self._is_in_skipped_context(element):
                continue
            if self._is_deleted(element):
                continue
            if local_name in {"t", "br", "tab"} and run_is_hidden(element):
                continue

            if local_name == "t":
                parts.append(getattr(element, "text", "") or "")
            elif local_name == "br":
                parts.append("\n")
            elif local_name == "tab":
                parts.append("\t")

        return "".join(parts)

    def _token_integrity_issues(
        self,
        *,
        doc_id: str,
        segment: Segment,
        translation_item: TranslationResultItem,
        anchor,
    ) -> list[QAIssue]:
        issues: list[QAIssue] = []
        expected_tokens = [token.placeholder for token in segment.tokens]
        actual_tokens = extract_placeholder_tokens(translation_item.translation)
        if actual_tokens != expected_tokens:
            issues.append(
                self._issue(
                    doc_id=doc_id,
                    code="token.placeholder_sequence_mismatch",
                    check_name="protected_token_integrity",
                    severity=IssueSeverity.ERROR,
                    heuristic=False,
                    message="Translation output placeholder sequence does not match the stored segment token order.",
                    segment=segment,
                    anchor=anchor,
                    metadata={
                        "expected_tokens": expected_tokens,
                        "actual_tokens": actual_tokens,
                    },
                )
            )
        if translation_item.preserved_tokens and translation_item.preserved_tokens != expected_tokens:
            issues.append(
                self._issue(
                    doc_id=doc_id,
                    code="token.preserved_token_list_mismatch",
                    check_name="protected_token_integrity",
                    severity=IssueSeverity.ERROR,
                    heuristic=False,
                    message="Translation result preserved_tokens does not match the stored segment token order.",
                    segment=segment,
                    anchor=anchor,
                    metadata={
                        "expected_tokens": expected_tokens,
                        "preserved_tokens": list(translation_item.preserved_tokens),
                    },
                )
            )
        return issues

    def _translation_anomaly_issues(
        self,
        *,
        doc_id: str,
        segment: Segment,
        translation_item: TranslationResultItem,
        anchor,
    ) -> list[QAIssue]:
        issues: list[QAIssue] = []
        source_text = segment.plain_source_text or segment.source_text
        translation_text = self._strip_placeholders(translation_item.translation)
        if not translation_text.strip():
            return issues

        normalized_source = self._normalized_text(source_text)
        normalized_translation = self._normalized_text(translation_text)

        if segment.is_translatable and normalized_source and normalized_source == normalized_translation:
            issues.append(
                self._issue(
                    doc_id=doc_id,
                    code="translation.identical_to_source",
                    check_name="missing_translation",
                    severity=IssueSeverity.WARNING,
                    heuristic=True,
                    message="Translation appears identical to the source text after placeholder stripping.",
                    segment=segment,
                    anchor=anchor,
                )
            )

        visible_source_length = len(self._normalized_text(source_text))
        visible_translation_length = len(self._normalized_text(translation_text))
        if visible_source_length >= 8 and visible_translation_length > 0:
            ratio = visible_translation_length / max(visible_source_length, 1)
            if ratio < 0.35 or ratio > 3.0:
                issues.append(
                    self._issue(
                        doc_id=doc_id,
                        code="translation.length_anomaly",
                        check_name="length_anomaly",
                        severity=IssueSeverity.WARNING,
                        heuristic=True,
                        message="Translation length differs substantially from the source text and should be checked manually.",
                        segment=segment,
                        anchor=anchor,
                        metadata={
                            "source_length": visible_source_length,
                            "translation_length": visible_translation_length,
                            "length_ratio": round(ratio, 4),
                        },
                    )
                )

        if (
            segment.is_translatable
            and LOWERCASE_LETTER_PATTERN.search(source_text)
            and self._contains(source_text, translation_text, case_sensitive=False)
            and normalized_source != normalized_translation
        ):
            issues.append(
                self._issue(
                    doc_id=doc_id,
                    code="translation.source_text_still_present",
                    check_name="missing_translation",
                    severity=IssueSeverity.WARNING,
                    heuristic=True,
                    message="Source-language text still appears in the translation output.",
                    segment=segment,
                    anchor=anchor,
                )
            )
        return issues

    def _protected_string_issues(
        self,
        *,
        doc_id: str,
        segment: Segment,
        context_package,
        comparison_text: str,
        comparison_scope: str,
        anchor,
    ) -> list[QAIssue]:
        issues: list[QAIssue] = []
        for protected_string in context_package.protected_strings:
            if not protected_string.text:
                continue

            source_count = self._count_occurrences(
                segment.plain_source_text or segment.source_text,
                protected_string.text,
                case_sensitive=protected_string.case_sensitive,
            )
            target_count = self._count_occurrences(
                comparison_text,
                protected_string.text,
                case_sensitive=protected_string.case_sensitive,
            )
            if target_count < source_count:
                issues.append(
                    self._issue(
                        doc_id=doc_id,
                        code="protected.identifier_missing",
                        check_name="protected_identifier_preservation",
                        severity=IssueSeverity.ERROR,
                        heuristic=False,
                        message=(
                            f"Protected string '{protected_string.text}' is not fully preserved in "
                            f"{comparison_scope.replace('_', ' ')}."
                        ),
                        segment=segment,
                        anchor=anchor,
                        metadata={
                            "protected_text": protected_string.text,
                            "preserve_reason": protected_string.preserve_reason,
                            "source_count": source_count,
                            "target_count": target_count,
                            "comparison_scope": comparison_scope,
                            "token_ids": list(protected_string.token_ids),
                        },
                    )
                )

        for literal in sorted(PROTECTED_LITERAL_SET):
            source_count = self._count_occurrences(
                segment.plain_source_text or segment.source_text,
                literal,
                case_sensitive=True,
            )
            if source_count == 0:
                continue
            target_count = self._count_occurrences(comparison_text, literal, case_sensitive=True)
            if target_count < source_count:
                issues.append(
                    self._issue(
                        doc_id=doc_id,
                        code="protected.required_literal_missing",
                        check_name="protected_identifier_preservation",
                        severity=IssueSeverity.ERROR,
                        heuristic=False,
                        message=f"Required protected identifier '{literal}' is not fully preserved in {comparison_scope.replace('_', ' ')}.",
                        segment=segment,
                        anchor=anchor,
                        metadata={
                            "protected_text": literal,
                            "source_count": source_count,
                            "target_count": target_count,
                            "comparison_scope": comparison_scope,
                        },
                    )
                )
        return issues

    def _terminology_issues(
        self,
        *,
        doc_id: str,
        segment: Segment,
        context_package,
        comparison_text: str,
        comparison_scope: str,
        anchor,
    ) -> list[QAIssue]:
        issues: list[QAIssue] = []
        for match in context_package.matched_terminology:
            for forbidden_alternative in match.forbidden_alternatives:
                if self._contains(comparison_text, forbidden_alternative, case_sensitive=False):
                    issues.append(
                        self._issue(
                            doc_id=doc_id,
                            code="terminology.forbidden_alternative_detected",
                            check_name="terminology_compliance",
                            severity=IssueSeverity.WARNING,
                            heuristic=True,
                            message=(
                                f"Translation contains a forbidden terminology alternative for source term "
                                f"'{match.source_term}'."
                            ),
                            segment=segment,
                            anchor=anchor,
                            metadata={
                                "source_term": match.source_term,
                                "target_term": match.target_term,
                                "forbidden_alternative": forbidden_alternative,
                                "comparison_scope": comparison_scope,
                            },
                        )
                    )
            if not self._contains(comparison_text, match.target_term, case_sensitive=match.case_sensitive):
                issues.append(
                    self._issue(
                        doc_id=doc_id,
                        code="terminology.target_not_observed",
                        check_name="terminology_compliance",
                        severity=IssueSeverity.WARNING,
                        heuristic=True,
                        message=(
                            f"Expected terminology target '{match.target_term}' was not observed in the "
                            f"{comparison_scope.replace('_', ' ')}."
                        ),
                        segment=segment,
                        anchor=anchor,
                        metadata={
                            "source_term": match.source_term,
                            "target_term": match.target_term,
                            "comparison_scope": comparison_scope,
                        },
                    )
                )
        return issues

    def _numeric_integrity_issues(
        self,
        *,
        doc_id: str,
        segment: Segment,
        comparison_text: str,
        comparison_scope: str,
        anchor,
    ) -> list[QAIssue]:
        issues: list[QAIssue] = []
        source_text = segment.plain_source_text or segment.source_text
        source_numbers = self._normalized_numbers(source_text)
        target_numbers = self._normalized_numbers(comparison_text)
        if source_numbers != target_numbers:
            issues.append(
                self._issue(
                    doc_id=doc_id,
                    code="numeric.number_mismatch",
                    check_name="numeric_integrity",
                    severity=IssueSeverity.ERROR,
                    heuristic=False,
                    message="Numeric values differ between the source text and the translated output.",
                    segment=segment,
                    anchor=anchor,
                    metadata={
                        "source_numbers": source_numbers,
                        "target_numbers": target_numbers,
                        "comparison_scope": comparison_scope,
                    },
                )
            )

        source_number_units = self._normalized_number_units(source_text)
        target_number_units = self._normalized_number_units(comparison_text)
        if source_number_units != target_number_units:
            issues.append(
                self._issue(
                    doc_id=doc_id,
                    code="numeric.unit_mismatch",
                    check_name="numeric_integrity",
                    severity=IssueSeverity.WARNING,
                    heuristic=True,
                    message="Number-plus-unit patterns differ between the source text and the translated output.",
                    segment=segment,
                    anchor=anchor,
                    metadata={
                        "source_number_units": source_number_units,
                        "target_number_units": target_number_units,
                        "comparison_scope": comparison_scope,
                    },
                )
            )
        return issues

    def _build_summary(
        self,
        *,
        issues: Sequence[QAIssue],
        segments: Sequence[Segment],
        translation_result: TranslationResult,
        missing_translation_count: int,
        skipped_reinsertion_count: int,
        review_reinsertion_count: int,
        needs_review_segment_count: int,
        translated_package_available: bool,
        support_counts_by_level: dict[str, int],
        support_reason_counts: dict[str, int],
    ) -> QASummary:
        severity_counts = Counter(issue.severity.value for issue in issues)
        code_counts = Counter(issue.code for issue in issues)
        check_counts = Counter(issue.check_name for issue in issues)
        notes = [
            "Token, package, and XML integrity checks are deterministic within the current supported OOXML scope.",
            "Terminology, length anomaly, and likely-untranslated checks are heuristic and should be reviewed by an operator.",
        ]
        if not translated_package_available:
            notes.append(
                "Translated package could not be reopened after structural checks, so final visible block text checks were limited."
            )
        return QASummary(
            checked_segment_count=len(segments),
            translated_segment_count=len(translation_result.items),
            needs_review_segment_count=needs_review_segment_count,
            missing_translation_count=missing_translation_count,
            skipped_reinsertion_count=skipped_reinsertion_count,
            review_reinsertion_count=review_reinsertion_count,
            issue_count=len(issues),
            error_count=severity_counts.get(IssueSeverity.ERROR.value, 0),
            warning_count=severity_counts.get(IssueSeverity.WARNING.value, 0),
            info_count=severity_counts.get(IssueSeverity.INFO.value, 0),
            issue_counts_by_code=dict(sorted(code_counts.items())),
            issue_counts_by_check=dict(sorted(check_counts.items())),
            issue_counts_by_severity=dict(sorted(severity_counts.items())),
            support_counts_by_level=support_counts_by_level,
            support_reason_counts=support_reason_counts,
            notes=notes,
        )

    def _coverage(self, *, translated_package_available: bool) -> QACoverage:
        notes = [
            "Protected identifier preservation is checked against final visible block text when the rebuilt package can be reopened and the stored block path resolves.",
            "Where final visible block text is unavailable, QA falls back to translation-result text for limited terminology/protected-string checks.",
        ]
        if not translated_package_available:
            notes.append("Final visible block validation coverage was reduced because the rebuilt DOCX could not be fully reopened.")
        return QACoverage(
            deterministic_checks=[
                "segment parity and mapping completeness",
                "placeholder token sequence integrity",
                "missing/empty translation detection",
                "protected identifier preservation for resolved supported blocks",
                "support-boundary classification for partial and unsupported structures",
                "numeric value comparison",
                "ZIP archive integrity",
                "OOXML XML parse validity for translated package parts",
                "OOXML root-tag stability for translated package parts",
            ],
            heuristic_checks=[
                "terminology target presence",
                "forbidden terminology alternative detection",
                "number-plus-unit anomaly detection",
                "suspicious length anomaly detection",
                "likely untranslated text detection",
            ],
            unsupported_areas=[
                "Hyperlink clickability and external target functionality are not exercised; only visible text and OOXML structure are checked.",
                "Bookmark navigability and field execution semantics are not validated beyond preserved XML structure and visible text.",
                "Text boxes, shape text, comments, and image-contained text remain outside the current extraction/reinsertion support set and are not validated here.",
                "Highlight color semantics are surfaced upstream but are not semantically validated in this QA stage.",
                "Microsoft Word application open/repair behavior is not validated automatically.",
            ],
            notes=notes,
        )

    def _summary_text(self, report: QAReport) -> str:
        lines = [
            "DOCX Translation QA Summary",
            f"Document ID: {report.doc_id or '-'}",
            f"Source DOCX: {report.source_docx or '-'}",
            f"Translated DOCX: {report.translated_docx or '-'}",
            "",
            "Counts",
            f"- Checked segments: {report.summary.checked_segment_count}",
            f"- Translation items: {report.summary.translated_segment_count}",
            f"- Segments needing review: {report.summary.needs_review_segment_count}",
            f"- Missing translations: {report.summary.missing_translation_count}",
            f"- Skipped reinsertion: {report.summary.skipped_reinsertion_count}",
            f"- Reinsertion review: {report.summary.review_reinsertion_count}",
            f"- Issues: {report.summary.issue_count}",
            f"- Errors: {report.summary.error_count}",
            f"- Warnings: {report.summary.warning_count}",
            f"- Info: {report.summary.info_count}",
            "",
            "Support Boundary Counts",
            f"- Fully supported: {report.summary.support_counts_by_level.get('fully_supported', 0)}",
            f"- Partially supported: {report.summary.support_counts_by_level.get('partially_supported', 0)}",
            f"- Unsupported: {report.summary.support_counts_by_level.get('unsupported', 0)}",
            "",
            "Top Issue Codes",
        ]
        for code, count in sorted(
            report.summary.issue_counts_by_code.items(),
            key=lambda item: (-item[1], item[0]),
        )[:10]:
            lines.append(f"- {code}: {count}")
        if not report.summary.issue_counts_by_code:
            lines.append("- none")

        lines.extend(
            [
                "",
                "Coverage",
                "- Deterministic checks:",
            ]
        )
        lines.extend(f"  - {entry}" for entry in report.coverage.deterministic_checks)
        lines.append("- Heuristic checks:")
        lines.extend(f"  - {entry}" for entry in report.coverage.heuristic_checks)
        lines.append("- Unsupported areas:")
        lines.extend(f"  - {entry}" for entry in report.coverage.unsupported_areas)

        if report.summary.notes:
            lines.append("")
            lines.append("Notes")
            lines.extend(f"- {note}" for note in report.summary.notes)

        return "\n".join(lines) + "\n"

    def _segment_anchor(
        self,
        segment: Segment | None,
        item_by_id: dict[str, CandidateTextNode],
    ):
        if segment is None:
            return None
        for item_id in segment.source_item_ids:
            item = item_by_id.get(item_id)
            if item is not None:
                return item.anchor
        return None

    def _issue(
        self,
        *,
        doc_id: str | None,
        code: str,
        check_name: str,
        severity: IssueSeverity,
        heuristic: bool,
        message: str,
        segment: Segment | None = None,
        anchor=None,
        segment_id: str | None = None,
        part_name: str | None = None,
        metadata: dict[str, object] | None = None,
    ) -> QAIssue:
        resolved_segment_id = segment.segment_id if segment is not None else segment_id
        resolved_part_name = part_name or (segment.part_name if segment is not None else None)
        issue_id = stable_identifier(
            doc_id or "unknown-doc",
            code,
            resolved_segment_id or "",
            resolved_part_name or "",
            message,
        )
        return QAIssue(
            issue_id=issue_id,
            severity=severity,
            code=code,
            check_name=check_name,
            heuristic=heuristic,
            message=message,
            part_name=resolved_part_name,
            segment_id=resolved_segment_id,
            anchor=anchor,
            metadata=metadata or {},
        )

    def _support_boundary_issues(
        self,
        *,
        doc_id: str,
        segment: Segment,
        anchor,
        effective_support_reasons: list[str],
    ) -> list[QAIssue]:
        issues: list[QAIssue] = []
        for reason in effective_support_reasons:
            rule = SUPPORT_MATRIX.get(reason)
            if rule is None or rule.level.value == "fully_supported":
                continue
            severity = IssueSeverity.ERROR if rule.level.value == "unsupported" else IssueSeverity.WARNING
            issues.append(
                self._issue(
                    doc_id=doc_id,
                    code=reason,
                    check_name="support_boundary",
                    severity=severity,
                    heuristic=False,
                    message=rule.description,
                    segment=segment,
                    anchor=anchor,
                    metadata={
                        "support_level": rule.level.value,
                        "feature": rule.feature,
                    },
                )
            )
        return issues

    def _contains(self, text: str, needle: str, *, case_sensitive: bool) -> bool:
        if case_sensitive:
            return needle in text
        return needle.casefold() in text.casefold()

    def _count_occurrences(self, text: str, needle: str, *, case_sensitive: bool) -> int:
        if not needle:
            return 0
        pattern = regex.escape(needle)
        flags = 0 if case_sensitive else regex.IGNORECASE
        return len(regex.findall(pattern, text, flags=flags))

    def _normalized_text(self, text: str) -> str:
        return WHITESPACE_PATTERN.sub(" ", text).strip()

    def _strip_placeholders(self, text: str) -> str:
        stripped = PLACEHOLDER_PATTERN.sub("", text)
        return self._normalized_text(stripped)

    def _normalized_numbers(self, text: str) -> list[str]:
        return [self._normalize_number(match.group(0)) for match in NUMBER_PATTERN.finditer(text)]

    def _normalized_number_units(self, text: str) -> list[tuple[str, str]]:
        pairs: list[tuple[str, str]] = []
        for match in NUMBER_UNIT_PATTERN.finditer(text):
            pairs.append(
                (
                    self._normalize_number(match.group("number")),
                    match.group("unit").strip(),
                )
            )
        return pairs

    def _normalize_number(self, value: str) -> str:
        return WHITESPACE_PATTERN.sub("", value).replace(",", ".")

    def _is_deleted(self, element: object) -> bool:
        for ancestor in getattr(element, "iterancestors", lambda: [])():
            tag = getattr(ancestor, "tag", None)
            if not isinstance(tag, str) or not tag.startswith("{"):
                continue
            namespace, local_name = tag[1:].split("}", 1)
            if namespace == WORDPROCESSINGML_NAMESPACE and local_name == "del":
                return True
        return False

    def _is_in_skipped_context(self, element: object) -> bool:
        for ancestor in getattr(element, "iterancestors", lambda: [])():
            tag = getattr(ancestor, "tag", None)
            if not isinstance(tag, str) or not tag.startswith("{"):
                continue
            _namespace, local_name = tag[1:].split("}", 1)
            if local_name in SKIPPED_CONTEXT_NAMES:
                return True
        return False


__all__ = ["PipelineQAValidator", "QAExecution"]
