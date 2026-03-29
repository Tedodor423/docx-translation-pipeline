from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from ..core import SUPPORT_MATRIX, count_support_levels, count_support_reasons
from ..core.enums import IssueSeverity, ReinsertionStatus, SupportLevel, TokenKind
from ..core.namespaces import OOXML_NAMESPACES
from ..exceptions import PipelineError
from ..models import (
    CandidateTextNode,
    ReinsertionReport,
    ReinsertionSegmentRecord,
    ReinsertionSummary,
    Segment,
    Token,
    TranslationResult,
    TranslationResultItem,
)
from ..ooxml import (
    WORDPROCESSINGML_NAMESPACE,
    nearest_ancestor,
    parse_xml_bytes,
    resolve_tree_path,
    serialize_xml,
    stable_element_path,
)
from ..ooxml.xml import require_lxml
from ..package import LoadedDocxPackage
from ..providers.tokens import PLACEHOLDER_PATTERN, extract_placeholder_tokens
from .protection import TokenProtectionService

LOGGER = logging.getLogger(__name__)

XML_SPACE_ATTRIBUTE = "{http://www.w3.org/XML/1998/namespace}space"
SUPPORTED_TOKEN_KINDS = {
    TokenKind.PROTECTED_IDENTIFIER,
    TokenKind.ABBREVIATION,
    TokenKind.HYPERLINK_START,
    TokenKind.HYPERLINK_END,
    TokenKind.BOOKMARK_START,
    TokenKind.BOOKMARK_END,
    TokenKind.FIELD_BEGIN,
    TokenKind.FIELD_SEPARATOR,
    TokenKind.FIELD_END,
    TokenKind.LINE_BREAK,
    TokenKind.TAB,
}


@dataclass(slots=True)
class TextGroup:
    elements: list[object] = field(default_factory=list)
    item_ids: list[str] = field(default_factory=list)
    run_fingerprints: list[str] = field(default_factory=list)


@dataclass(slots=True)
class PendingAssignment:
    element: object
    text: str


@dataclass(slots=True)
class SegmentPlan:
    assignments: list[PendingAssignment]
    notes: list[str]
    metadata: dict[str, object]


@dataclass(slots=True)
class ReinsertionExecution:
    output_docx: Path
    report: ReinsertionReport


class ReinsertionPlanError(PipelineError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class ReinsertionService:
    """Safely rewrite visible OOXML text for supported block-level segment mappings."""

    def __init__(
        self,
        *,
        protection_service: TokenProtectionService | None = None,
        unsafe_disable_review_filters: bool = False,
        unsafe_allow_non_translatable_replacement: bool = False,
        unsafe_allow_mixed_formatting_replacement: bool = False,
        unsafe_ignore_reported_token_mismatch: bool = False,
        logger: logging.Logger | None = None,
    ) -> None:
        self._protection = protection_service or TokenProtectionService()
        self._unsafe_disable_review_filters = unsafe_disable_review_filters
        self._unsafe_allow_non_translatable_replacement = unsafe_allow_non_translatable_replacement
        self._unsafe_allow_mixed_formatting_replacement = unsafe_allow_mixed_formatting_replacement
        self._unsafe_ignore_reported_token_mismatch = unsafe_ignore_reported_token_mismatch
        self._logger = logger or LOGGER

    def reinsert(
        self,
        *,
        package: LoadedDocxPackage,
        segments: list[Segment],
        extraction_items: list[CandidateTextNode],
        translation_result: TranslationResult,
        output_docx: Path,
    ) -> ReinsertionExecution:
        self._validate_translation_target(package=package, translation_result=translation_result)
        item_by_id = {item.item_id: item for item in extraction_items}
        translation_by_segment, duplicate_segment_ids = self._translation_index(translation_result)
        unused_translation_segment_ids = sorted(
            set(translation_by_segment).difference(segment.segment_id for segment in segments)
        )
        part_roots: dict[str, object] = {}
        modified_parts: set[str] = set()
        records: list[ReinsertionSegmentRecord] = []

        for segment in segments:
            record = self._reinsert_segment(
                package=package,
                segment=segment,
                item_by_id=item_by_id,
                translation_by_segment=translation_by_segment,
                duplicate_segment_ids=duplicate_segment_ids,
                part_roots=part_roots,
                modified_parts=modified_parts,
            )
            records.append(record)

        serialized_parts = {
            part_name: serialize_xml(part_roots[part_name])
            for part_name in modified_parts
        }
        self._validate_serialized_parts(
            part_roots=part_roots,
            serialized_parts=serialized_parts,
        )
        self._write_rebuilt_docx(package=package, output_docx=output_docx, modified_parts=serialized_parts)
        self._verify_output_archive(output_docx=output_docx, modified_part_names=serialized_parts.keys())

        status_counts = Counter(record.status for record in records)
        reason_counts = Counter(record.reason for record in records)
        updated_part_names = sorted(modified_parts)
        summary = ReinsertionSummary(
            total_segment_count=len(records),
            reinserted_segment_count=status_counts.get(ReinsertionStatus.REINSERTED, 0),
            skipped_segment_count=status_counts.get(ReinsertionStatus.SKIPPED, 0),
            review_segment_count=status_counts.get(ReinsertionStatus.REVIEW, 0),
            updated_part_count=len(updated_part_names),
            updated_part_names=updated_part_names,
            support_counts_by_level=count_support_levels(record.support_level for record in records),
            support_reason_counts=count_support_reasons(
                reason
                for record in records
                for reason in record.support_reasons
            ),
            notes=[
                "Only supported block-level visible text nodes were rewritten.",
                "Unsupported mixed-style or cross-boundary cases were skipped for manual review.",
                "Modified XML parts are reserialized with lxml; lexical formatting may normalize even when OOXML structure is preserved.",
                *(
                    [
                        "Unsafe relaxed reinsertion mode was enabled: review-only filters were bypassed, but structural and token-integrity hard blocks still remained active."
                    ]
                    if self._unsafe_disable_review_filters
                    else []
                ),
                *(
                    [
                        "Unsafe non-translatable override was enabled: segments previously classified as non-translatable may still be rewritten when a translation result exists."
                    ]
                    if self._unsafe_allow_non_translatable_replacement
                    else []
                ),
                *(
                    [
                        "Unsafe mixed-formatting override was enabled: mixed-style text groups may be flattened into the first writable run, which can degrade formatting fidelity."
                    ]
                    if self._unsafe_allow_mixed_formatting_replacement
                    else []
                ),
                *(
                    [
                        "Unsafe reported-token-mismatch override was enabled: provider preserved_tokens metadata may be ignored when the actual translated placeholder sequence still validates."
                    ]
                    if self._unsafe_ignore_reported_token_mismatch
                    else []
                ),
            ],
        )
        report = ReinsertionReport(
            doc_id=package.doc_id,
            source_docx=str(package.source_path),
            output_docx=str(output_docx),
            segments=records,
            summary=summary,
            metadata={
                "translation_request_id": translation_result.request_id,
                "translation_provider_kind": translation_result.provider_kind.value,
                "translation_dry_run": translation_result.dry_run,
                "duplicate_translation_segment_ids": sorted(duplicate_segment_ids),
                "unused_translation_segment_ids": unused_translation_segment_ids,
                "status_counts": {status.value: count for status, count in sorted(status_counts.items(), key=lambda item: item[0].value)},
                "reason_counts": dict(sorted(reason_counts.items())),
                "attention_segment_ids": [
                    record.segment_id
                    for record in records
                    if record.status != ReinsertionStatus.REINSERTED
                ],
                "translation_doc_id": translation_result.metadata.get("doc_id"),
                "translation_doc_id_verified": translation_result.metadata.get("doc_id") == package.doc_id
                if translation_result.metadata.get("doc_id")
                else False,
                "unsafe_disable_review_filters": self._unsafe_disable_review_filters,
                "unsafe_allow_non_translatable_replacement": self._unsafe_allow_non_translatable_replacement,
                "unsafe_allow_mixed_formatting_replacement": self._unsafe_allow_mixed_formatting_replacement,
                "unsafe_ignore_reported_token_mismatch": self._unsafe_ignore_reported_token_mismatch,
            },
        )
        self._logger.info(
            "Rebuilt DOCX with %d reinserted segment(s), %d skipped segment(s), and %d review segment(s).",
            summary.reinserted_segment_count,
            summary.skipped_segment_count,
            summary.review_segment_count,
        )
        return ReinsertionExecution(output_docx=output_docx, report=report)

    def _translation_index(
        self,
        translation_result: TranslationResult,
    ) -> tuple[dict[str, TranslationResultItem], set[str]]:
        translation_by_segment: dict[str, TranslationResultItem] = {}
        duplicate_segment_ids: set[str] = set()
        for item in translation_result.items:
            if item.segment_id in translation_by_segment:
                duplicate_segment_ids.add(item.segment_id)
            translation_by_segment[item.segment_id] = item
        return translation_by_segment, duplicate_segment_ids

    def _validate_translation_target(
        self,
        *,
        package: LoadedDocxPackage,
        translation_result: TranslationResult,
    ) -> None:
        translation_doc_id = translation_result.metadata.get("doc_id")
        if translation_doc_id is None:
            return
        if str(translation_doc_id) != package.doc_id:
            raise PipelineError(
                "Translation result metadata doc_id does not match the source DOCX package; refusing reinsertion."
            )

    def _reinsert_segment(
        self,
        *,
        package: LoadedDocxPackage,
        segment: Segment,
        item_by_id: dict[str, CandidateTextNode],
        translation_by_segment: dict[str, TranslationResultItem],
        duplicate_segment_ids: set[str],
        part_roots: dict[str, object],
        modified_parts: set[str],
    ) -> ReinsertionSegmentRecord:
        unsupported_reasons = [
            reason
            for reason in segment.support_reasons
            if reason.startswith("unsupported_")
        ]
        if segment.support_level == SupportLevel.UNSUPPORTED or unsupported_reasons:
            return self._record(
                segment=segment,
                status=ReinsertionStatus.SKIPPED,
                reason=unsupported_reasons[0] if unsupported_reasons else "unsupported_structure",
                notes=["Segment belongs to an unsupported OOXML support boundary and was left unchanged."],
            )

        if not segment.is_translatable and not self._unsafe_allow_non_translatable_replacement:
            return self._record(
                segment=segment,
                status=ReinsertionStatus.SKIPPED,
                reason="segment_not_translatable",
                notes=["Segment contains no visible translatable text and was left unchanged."],
            )

        if segment.segment_id in duplicate_segment_ids:
            return self._record(
                segment=segment,
                status=ReinsertionStatus.REVIEW,
                reason="duplicate_translation_result",
                notes=["Multiple translation results were found for this segment."],
            )

        translation_item = translation_by_segment.get(segment.segment_id)
        if translation_item is None:
            return self._record(
                segment=segment,
                status=ReinsertionStatus.SKIPPED,
                reason="translation_missing",
                notes=["No translation result was found for this segment."],
            )

        if segment.requires_review and not self._unsafe_disable_review_filters:
            boundary_review_reason = None
            if "partial_highlight_semantics" in segment.support_reasons:
                boundary_review_reason = "partial_highlight_semantics"
            return self._record(
                segment=segment,
                status=ReinsertionStatus.REVIEW,
                reason=boundary_review_reason or "segment_requires_review",
                notes=list(segment.warnings) or ["Segment was flagged earlier for manual review."],
            )

        if translation_item.needs_review and not self._unsafe_disable_review_filters:
            return self._record(
                segment=segment,
                status=ReinsertionStatus.REVIEW,
                reason="translation_requires_review",
                notes=["Translation result was marked as needing review and was not reinserted."],
            )

        if self._has_blocking_translation_errors(translation_item):
            return self._record(
                segment=segment,
                status=ReinsertionStatus.REVIEW,
                reason="translation_has_error_issue",
                notes=["Translation result contains error-severity validation issues and was not reinserted."],
            )

        if segment.block_xml_path is None:
            return self._record(
                segment=segment,
                status=ReinsertionStatus.REVIEW,
                reason="segment_missing_block_xml_path",
                notes=["Segment has no block XML path for safe reinsertion."],
            )

        if not translation_item.translation.strip():
            return self._record(
                segment=segment,
                status=ReinsertionStatus.REVIEW,
                reason="translation_empty",
                notes=["Translation text is empty for a translatable segment."],
            )

        part_root = part_roots.get(segment.part_name)
        if part_root is None:
            part_root = package.read_xml_root(segment.part_name)
            part_roots[segment.part_name] = part_root

        block_element = resolve_tree_path(part_root, segment.block_xml_path)
        if block_element is None:
            return self._record(
                segment=segment,
                status=ReinsertionStatus.REVIEW,
                reason="block_not_found",
                notes=["The original OOXML block could not be resolved from its stored XML path."],
            )

        unsupported_token_kinds = sorted(
            {token.kind.value for token in segment.tokens if token.kind not in SUPPORTED_TOKEN_KINDS}
        )
        if unsupported_token_kinds:
            return self._record(
                segment=segment,
                status=ReinsertionStatus.REVIEW,
                reason="unsupported_token_kind",
                notes=[f"Unsupported token kind(s): {', '.join(unsupported_token_kinds)}."],
            )

        try:
            plan = self._build_segment_plan(
                block_element=block_element,
                segment=segment,
                item_by_id=item_by_id,
                translation_item=translation_item,
            )
        except ReinsertionPlanError as exc:
            return self._record(
                segment=segment,
                status=ReinsertionStatus.REVIEW,
                reason=exc.code,
                notes=[str(exc)],
            )
        except PipelineError as exc:
            return self._record(
                segment=segment,
                status=ReinsertionStatus.REVIEW,
                reason="reinsertion_plan_failed",
                notes=[str(exc)],
            )

        for assignment in plan.assignments:
            self._set_text(assignment.element, assignment.text)

        modified_parts.add(segment.part_name)
        return self._record(
            segment=segment,
            status=ReinsertionStatus.REINSERTED,
            reason="segment_reinserted",
            notes=plan.notes,
            metadata=plan.metadata,
        )

    def _build_segment_plan(
        self,
        *,
        block_element: object,
        segment: Segment,
        item_by_id: dict[str, CandidateTextNode],
        translation_item: TranslationResultItem,
    ) -> SegmentPlan:
        expected_placeholders = [token.placeholder for token in segment.tokens]
        actual_placeholders = extract_placeholder_tokens(translation_item.translation)
        if actual_placeholders != expected_placeholders:
            raise PipelineError(
                "Translation placeholders do not match the stored segment token order."
            )
        if (
            translation_item.preserved_tokens
            and translation_item.preserved_tokens != expected_placeholders
            and not self._unsafe_ignore_reported_token_mismatch
        ):
            raise PipelineError(
                "TranslationResultItem.preserved_tokens does not match the stored segment token order."
            )

        source_item_id_set = set(segment.source_item_ids)
        item_by_path = {
            item.anchor.xml_path: item
            for item_id, item in item_by_id.items()
            if item_id in source_item_id_set
        }
        protected_token_by_item_id: dict[str, Token] = {}
        token_by_event_key: dict[tuple[str, str], Token] = {}
        for token in segment.tokens:
            if token.kind in {TokenKind.PROTECTED_IDENTIFIER, TokenKind.ABBREVIATION}:
                for item_id in token.source_item_ids:
                    protected_token_by_item_id[item_id] = token
            for anchor_xml_path in token.anchor_xml_paths:
                token_by_event_key[(token.kind.value, anchor_xml_path)] = token

        groups: list[TextGroup] = [TextGroup()]
        ordered_placeholders: list[str] = []
        assignments: list[PendingAssignment] = []
        seen_token_ids: set[str] = set()

        def push_placeholder(token: Token) -> None:
            ordered_placeholders.append(token.placeholder)
            seen_token_ids.add(token.token_id)
            groups.append(TextGroup())

        lxml_etree = require_lxml()
        for event, element in lxml_etree.iterwalk(block_element, events=("start", "end")):
            tag = getattr(element, "tag", None)
            if not isinstance(tag, str) or not tag.startswith("{"):
                continue
            local_name = tag.rsplit("}", 1)[1]
            element_path = stable_element_path(element)

            if event == "start" and local_name == "t":
                item = item_by_path.get(element_path)
                if item is None:
                    continue
                if item.classification.value == "protected":
                    token = protected_token_by_item_id.get(item.item_id)
                    if token is None:
                        raise PipelineError(
                            f"Missing protected token mapping for source item {item.item_id}."
                        )
                    assignments.append(PendingAssignment(element=element, text=token.source_text))
                    push_placeholder(token)
                else:
                    groups[-1].elements.append(element)
                    groups[-1].item_ids.append(item.item_id)
                    groups[-1].run_fingerprints.append(self._run_fingerprint(element))
                continue

            if event == "start" and local_name == "br":
                token = token_by_event_key.get((TokenKind.LINE_BREAK.value, element_path))
                if token is not None:
                    push_placeholder(token)
                continue

            if event == "start" and local_name == "tab":
                token = token_by_event_key.get((TokenKind.TAB.value, element_path))
                if token is not None:
                    push_placeholder(token)
                continue

            if event == "start" and local_name == "bookmarkStart":
                token = token_by_event_key.get((TokenKind.BOOKMARK_START.value, element_path))
                if token is not None:
                    push_placeholder(token)
                continue

            if event == "start" and local_name == "bookmarkEnd":
                token = token_by_event_key.get((TokenKind.BOOKMARK_END.value, element_path))
                if token is not None:
                    push_placeholder(token)
                continue

            if local_name == "hyperlink":
                token_kind = TokenKind.HYPERLINK_START if event == "start" else TokenKind.HYPERLINK_END
                token = token_by_event_key.get((token_kind.value, element_path))
                if token is not None:
                    push_placeholder(token)
                continue

            if event == "start" and local_name == "fldChar":
                fld_type = (element.get(f"{{{WORDPROCESSINGML_NAMESPACE}}}fldCharType") or "").lower()
                kind = {
                    "begin": TokenKind.FIELD_BEGIN,
                    "separate": TokenKind.FIELD_SEPARATOR,
                    "end": TokenKind.FIELD_END,
                }.get(fld_type)
                if kind is None:
                    continue
                token = token_by_event_key.get((kind.value, element_path))
                if token is not None:
                    push_placeholder(token)
                continue

        if ordered_placeholders != expected_placeholders:
            raise PipelineError("Stored segment token order does not match the current OOXML block traversal.")
        if len(seen_token_ids) != len(segment.tokens):
            raise PipelineError("Not all stored tokens could be resolved back into the OOXML block.")

        translated_chunks = PLACEHOLDER_PATTERN.split(translation_item.translation)
        if len(translated_chunks) != len(groups):
            raise PipelineError("Translated text could not be split into the expected text/token groups.")

        assignment_count_before_groups = len(assignments)
        unsafe_style_groups = 0
        empty_structure_mismatches = 0

        for group, chunk in zip(groups, translated_chunks):
            if not group.elements:
                if chunk:
                    empty_structure_mismatches += 1
                continue

            if len(set(group.run_fingerprints)) > 1:
                if self._unsafe_allow_mixed_formatting_replacement:
                    assignments.append(PendingAssignment(element=group.elements[0], text=chunk))
                    for element in group.elements[1:]:
                        assignments.append(PendingAssignment(element=element, text=""))
                    unsafe_style_groups += 1
                    continue
                unsafe_style_groups += 1
                continue

            assignments.append(PendingAssignment(element=group.elements[0], text=chunk))
            for element in group.elements[1:]:
                assignments.append(PendingAssignment(element=element, text=""))

        if empty_structure_mismatches:
            raise PipelineError(
                "Translated text crossed a preserved inline structural boundary with no writable text slot."
            )
        if unsafe_style_groups and not self._unsafe_allow_mixed_formatting_replacement:
            raise ReinsertionPlanError(
                "mixed_formatting_risk",
                "Reinsertion would require redistributing translated text across mixed-style runs, which is not supported safely yet.",
            )

        if len(assignments) == assignment_count_before_groups:
            raise PipelineError("No writable text assignments were produced for the segment.")

        return SegmentPlan(
            assignments=assignments,
            notes=[
                "Visible text was reinserted by block-level OOXML mapping.",
                "Protected placeholders were expanded back to their original source text or preserved inline boundaries.",
                *(
                    [
                        "Mixed-formatting groups were force-flattened into the first writable run because the unsafe mixed-formatting override was enabled."
                    ]
                    if unsafe_style_groups and self._unsafe_allow_mixed_formatting_replacement
                    else []
                ),
            ],
            metadata={
                "token_count": len(segment.tokens),
                "text_group_count": len(groups),
                "writable_node_count": sum(len(group.elements) for group in groups),
                "mixed_formatting_group_count": unsafe_style_groups,
            },
        )

    def _run_fingerprint(self, text_element: object) -> str:
        run = nearest_ancestor(text_element, WORDPROCESSINGML_NAMESPACE, "r")
        if run is None:
            return ""
        run_properties = run.find("./w:rPr", namespaces=OOXML_NAMESPACES)
        if run_properties is None:
            return ""
        from ..ooxml.xml import require_lxml

        etree_module = require_lxml()
        return etree_module.tostring(run_properties, encoding="unicode", with_tail=False)

    def _set_text(self, element: object, text: str) -> None:
        if text:
            setattr(element, "text", text)
        else:
            setattr(element, "text", "")

        if self._requires_xml_space_preserve(text):
            element.set(XML_SPACE_ATTRIBUTE, "preserve")
        elif element.get(XML_SPACE_ATTRIBUTE) is not None:
            del element.attrib[XML_SPACE_ATTRIBUTE]

    def _requires_xml_space_preserve(self, text: str) -> bool:
        return text.startswith(" ") or text.endswith(" ") or "  " in text

    def _write_rebuilt_docx(
        self,
        *,
        package: LoadedDocxPackage,
        output_docx: Path,
        modified_parts: dict[str, bytes],
    ) -> None:
        output_docx.parent.mkdir(parents=True, exist_ok=True)
        with ZipFile(BytesIO(package.package_bytes), mode="r") as source_archive:
            with ZipFile(output_docx, mode="w") as output_archive:
                for info in source_archive.infolist():
                    part_name = info.filename.lstrip("/")
                    payload = modified_parts.get(part_name, source_archive.read(info.filename))
                    output_archive.writestr(info, payload)

    def _validate_serialized_parts(
        self,
        *,
        part_roots: dict[str, object],
        serialized_parts: dict[str, bytes],
    ) -> None:
        for part_name, serialized_xml in serialized_parts.items():
            reparsed_root = parse_xml_bytes(serialized_xml)
            original_root = part_roots[part_name]
            if getattr(reparsed_root, "tag", None) != getattr(original_root, "tag", None):
                raise PipelineError(
                    f"Serialized XML root tag changed unexpectedly for part {part_name}."
                )

    def _verify_output_archive(
        self,
        *,
        output_docx: Path,
        modified_part_names,
    ) -> None:
        expected_parts = {str(part_name).lstrip("/") for part_name in modified_part_names}
        with ZipFile(output_docx, mode="r") as archive:
            corrupt_entry = archive.testzip()
            if corrupt_entry is not None:
                raise PipelineError(
                    f"Rebuilt DOCX archive failed ZIP integrity verification at entry: {corrupt_entry}"
                )

            available_parts = {name.lstrip("/") for name in archive.namelist()}
            missing_parts = sorted(expected_parts.difference(available_parts))
            if missing_parts:
                raise PipelineError(
                    "Rebuilt DOCX archive is missing modified OOXML part(s): "
                    + ", ".join(missing_parts)
                )

    def _record(
        self,
        *,
        segment: Segment,
        status: ReinsertionStatus,
        reason: str,
        notes: list[str],
        metadata: dict[str, object] | None = None,
    ) -> ReinsertionSegmentRecord:
        support_reasons = list(segment.support_reasons)
        if reason in SUPPORT_MATRIX and reason not in support_reasons:
            support_reasons.append(reason)
        support_level = SupportLevel.UNSUPPORTED if any(
            support_reason.startswith("unsupported_") for support_reason in support_reasons
        ) else segment.support_level
        if reason == "mixed_formatting_risk":
            support_level = SupportLevel.PARTIALLY_SUPPORTED

        return ReinsertionSegmentRecord(
            segment_id=segment.segment_id,
            part_name=segment.part_name,
            block_id=segment.block_id,
            block_xml_path=segment.block_xml_path,
            support_level=support_level,
            support_reasons=support_reasons,
            status=status,
            reason=reason,
            token_count=len(segment.tokens),
            notes=notes,
            metadata=metadata or {},
        )

    def _has_blocking_translation_errors(self, translation_item: TranslationResultItem) -> bool:
        error_codes = {
            (issue.code or "").strip().lower()
            for issue in translation_item.issues
            if issue.severity == IssueSeverity.ERROR
        }
        if not error_codes:
            return False
        if not self._unsafe_disable_review_filters:
            return True
        hard_blocking_codes = {
            "tokens.translation_mismatch",
            "protected_string.missing_from_translation",
        }
        if not self._unsafe_ignore_reported_token_mismatch:
            hard_blocking_codes.add("tokens.reported_mismatch")
        return any(code in hard_blocking_codes for code in error_codes)


__all__ = ["ReinsertionExecution", "ReinsertionService"]
