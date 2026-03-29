from __future__ import annotations

import csv
from collections import Counter
from pathlib import Path

from ..core.enums import RecommendedAction, ReinsertionStatus, SegmentOutcomeStatus
from ..models import (
    ReinsertionReport,
    ReinsertionSegmentRecord,
    Segment,
    SegmentOutcomeReport,
    SegmentOutcomeSummary,
    TranslationRequest,
    TranslationRequestItem,
    TranslationResult,
    TranslationResultItem,
)

_TOKEN_INTEGRITY_CODES = {
    "translation_result.placeholder_mismatch",
    "translation_result.protected_string.missing_from_translation",
}

_TOKEN_INTEGRITY_RETRYABLE_CODES = {
    "translation_result.tokens.reported_mismatch",
    "translation_result.tokens.report_translation_disagree",
}

_STRUCTURAL_REASON_CODES = {
    "mixed_formatting_risk",
    "segment_missing_block_xml_path",
    "block_not_found",
    "unsupported_token_kind",
    "reinsertion_plan_failed",
}

_RETRYABLE_REASONS = {
    "translation_missing",
    "translation_empty",
    "duplicate_translation_result",
}

_MANUAL_WORD_REVIEW_CODES = {
    "translation_result.ambiguous_term",
    "translation_result.proper_name",
    "translation_result.todo_present",
    "translation_result.token_paren_mismatch_context",
    "translation_result.formatting",
    "translation_result.formatting_reference",
    "segment_requires_review",
    "partial_highlight_semantics",
}


def build_segment_outcome_report(
    *,
    segments: list[Segment],
    translation_result: TranslationResult,
    reinsertion_report: ReinsertionReport,
    translation_request: TranslationRequest | None = None,
) -> tuple[ReinsertionReport, SegmentOutcomeReport]:
    segment_by_id = {segment.segment_id: segment for segment in segments}
    translation_by_segment_id = {item.segment_id: item for item in translation_result.items}
    request_by_segment_id = (
        {item.segment_id: item for item in translation_request.items}
        if translation_request is not None
        else {}
    )

    enriched_records: list[ReinsertionSegmentRecord] = []
    outcome_counts: Counter[str] = Counter()
    reason_code_counts: Counter[str] = Counter()
    recommended_action_counts: Counter[str] = Counter()
    problematic_segment_ids: list[str] = []
    retriable_segment_ids: list[str] = []

    for record in reinsertion_report.segments:
        segment = segment_by_id.get(record.segment_id)
        translation_item = translation_by_segment_id.get(record.segment_id)
        request_item = request_by_segment_id.get(record.segment_id)

        issue_codes = _normalized_issue_codes(translation_item)
        source_text = None
        if segment is not None:
            source_text = segment.plain_source_text or segment.source_text
        translation_text = translation_item.translation if translation_item is not None else None
        section_hint = _section_hint(segment=segment, request_item=request_item)

        outcome_status, reason_code, retriable, recommended_action = _classify_record(
            record=record,
            translation_item=translation_item,
            issue_codes=issue_codes,
        )

        enriched = record.model_copy(
            update={
                "outcome_status": outcome_status,
                "reason_code": reason_code,
                "retriable": retriable,
                "recommended_action": recommended_action,
                "section_chapter_hint": section_hint,
                "source_text": source_text,
                "translation_text": translation_text,
                "translation_issue_codes": issue_codes,
            }
        )
        enriched_records.append(enriched)

        outcome_counts[outcome_status.value] += 1
        reason_code_counts[reason_code] += 1
        recommended_action_counts[recommended_action.value] += 1
        if outcome_status != SegmentOutcomeStatus.CLEAN_REINSERTED:
            problematic_segment_ids.append(enriched.segment_id)
        if retriable:
            retriable_segment_ids.append(enriched.segment_id)

    updated_report = reinsertion_report.model_copy(
        update={
            "segments": enriched_records,
            "metadata": {
                **reinsertion_report.metadata,
                "outcome_counts": dict(sorted(outcome_counts.items())),
                "reason_code_counts": dict(
                    sorted(
                        Counter(
                            (record.reason_code or record.reason or "unknown")
                            for record in enriched_records
                            if record.outcome_status not in {SegmentOutcomeStatus.CLEAN_REINSERTED, SegmentOutcomeStatus.RECOVERED_AFTER_RETRY}
                        ).items()
                    )
                ),
                "recommended_action_counts": dict(
                    sorted(
                        Counter(
                            record.recommended_action.value
                            for record in enriched_records
                            if record.outcome_status not in {SegmentOutcomeStatus.CLEAN_REINSERTED, SegmentOutcomeStatus.RECOVERED_AFTER_RETRY}
                        ).items()
                    )
                ),
                "problematic_segment_ids": problematic_segment_ids,
                "retriable_segment_ids": retriable_segment_ids,
            },
        }
    )

    outcome_report = SegmentOutcomeReport(
        doc_id=reinsertion_report.doc_id,
        source_docx=reinsertion_report.source_docx,
        output_docx=reinsertion_report.output_docx,
        segments=enriched_records,
        summary=SegmentOutcomeSummary(
            total_segment_count=len(enriched_records),
            problematic_segment_count=len(problematic_segment_ids),
            initial_problematic_count=len(problematic_segment_ids),
            recovered_after_retry_count=0,
            unresolved_after_retry_count=len(problematic_segment_ids),
            retriable_segment_count=len(retriable_segment_ids),
            outcome_counts=dict(sorted(outcome_counts.items())),
            reason_code_counts=dict(
                sorted(
                    Counter(
                        (record.reason_code or record.reason or "unknown")
                        for record in enriched_records
                        if record.outcome_status not in {SegmentOutcomeStatus.CLEAN_REINSERTED, SegmentOutcomeStatus.RECOVERED_AFTER_RETRY}
                    ).items()
                )
            ),
            recommended_action_counts=dict(
                sorted(
                    Counter(
                        record.recommended_action.value
                        for record in enriched_records
                        if record.outcome_status not in {SegmentOutcomeStatus.CLEAN_REINSERTED, SegmentOutcomeStatus.RECOVERED_AFTER_RETRY}
                    ).items()
                )
            ),
            notes=[
                "clean_reinserted means the segment was written back without later retry handling.",
                "recovered_after_retry means the segment initially failed a clean pass but was later recovered by the bounded retry flow.",
                "The CSV review table contains every unresolved non-clean segment outcome for operator triage.",
            ],
        ),
        metadata={
            "problematic_segment_ids": problematic_segment_ids,
            "retriable_segment_ids": retriable_segment_ids,
            "translation_request_id": translation_result.request_id,
            "translation_provider_kind": translation_result.provider_kind.value,
        },
    )
    return updated_report, outcome_report


def write_problematic_segments_csv(
    *,
    report: SegmentOutcomeReport,
    path: Path,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "segment_id",
                "part_name",
                "section_chapter_hint",
                "source_text",
                "translation_text",
                "status",
                "reason_code",
                "retriable",
                "recommended_action",
                "support_level",
                "support_reasons",
                "translation_issue_codes",
                "block_xml_path",
            ]
        )
        for record in report.segments:
            if record.outcome_status == SegmentOutcomeStatus.CLEAN_REINSERTED:
                continue
            writer.writerow(
                [
                    record.segment_id,
                    record.part_name,
                    record.section_chapter_hint or "",
                    record.source_text or "",
                    record.translation_text or "",
                    record.outcome_status.value if record.outcome_status is not None else "",
                    record.reason_code or "",
                    "true" if record.retriable else "false",
                    record.recommended_action.value,
                    record.support_level.value,
                    " | ".join(record.support_reasons),
                    " | ".join(record.translation_issue_codes),
                    record.block_xml_path or "",
                ]
            )


def _section_hint(*, segment: Segment | None, request_item: TranslationRequestItem | None) -> str | None:
    if request_item is not None and request_item.chapter_section_hint:
        return request_item.chapter_section_hint
    if segment is None:
        return None
    for key in ("chapter_section_hint", "section_hint", "heading_hint"):
        value = segment.metadata.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return None


def _normalized_issue_codes(translation_item: TranslationResultItem | None) -> list[str]:
    if translation_item is None:
        return []
    normalized: list[str] = []
    for issue in translation_item.issues:
        code = issue.code.strip()
        lowered = code.lower()
        if lowered.startswith(("translation_result.", "translation.", "reinsertion.", "review.")):
            normalized_code = lowered
        else:
            normalized_code = f"translation_result.{lowered}"
        if normalized_code not in normalized:
            normalized.append(normalized_code)
    return normalized


def _classify_record(
    *,
    record: ReinsertionSegmentRecord,
    translation_item: TranslationResultItem | None,
    issue_codes: list[str],
) -> tuple[SegmentOutcomeStatus, str, bool, RecommendedAction]:
    unsupported_reason = next((reason for reason in record.support_reasons if reason.startswith("unsupported_")), None)
    if unsupported_reason is not None:
        return (
            SegmentOutcomeStatus.UNSUPPORTED,
            unsupported_reason,
            False,
            RecommendedAction.MANUAL_XML_REVIEW,
        )

    if record.reason == "segment_not_translatable":
        return (
            SegmentOutcomeStatus.NON_TRANSLATABLE,
            "segment_not_translatable",
            False,
            RecommendedAction.LEAVE_UNCHANGED,
        )

    if record.status == ReinsertionStatus.REINSERTED:
        return (
            SegmentOutcomeStatus.CLEAN_REINSERTED,
            record.reason,
            False,
            RecommendedAction.LEAVE_UNCHANGED,
        )

    token_issue = next((code for code in issue_codes if code in _TOKEN_INTEGRITY_CODES), None)
    if token_issue is not None:
        return (
            SegmentOutcomeStatus.HARD_BLOCKED_TOKEN_INTEGRITY,
            token_issue,
            False,
            RecommendedAction.MANUAL_XML_REVIEW,
        )

    retryable_token_issue = next((code for code in issue_codes if code in _TOKEN_INTEGRITY_RETRYABLE_CODES), None)
    if retryable_token_issue is not None:
        return (
            SegmentOutcomeStatus.REVIEW_REQUIRED,
            retryable_token_issue,
            True,
            RecommendedAction.RETRY_AUTOMATIC,
        )

    if record.reason in _STRUCTURAL_REASON_CODES:
        return (
            SegmentOutcomeStatus.HARD_BLOCKED_STRUCTURAL,
            record.reason,
            False,
            RecommendedAction.MANUAL_XML_REVIEW,
        )

    if record.reason in _RETRYABLE_REASONS:
        return (
            SegmentOutcomeStatus.REVIEW_REQUIRED,
            record.reason,
            True,
            RecommendedAction.RETRY_AUTOMATIC,
        )

    reason_code = issue_codes[0] if issue_codes else record.reason
    if reason_code in _MANUAL_WORD_REVIEW_CODES:
        return (
            SegmentOutcomeStatus.REVIEW_REQUIRED,
            reason_code,
            False,
            RecommendedAction.MANUAL_WORD_REVIEW,
        )

    if translation_item is not None and translation_item.needs_review:
        return (
            SegmentOutcomeStatus.REVIEW_REQUIRED,
            reason_code,
            True,
            RecommendedAction.RETRY_AUTOMATIC,
        )

    return (
        SegmentOutcomeStatus.REVIEW_REQUIRED,
        reason_code,
        False,
        RecommendedAction.MANUAL_WORD_REVIEW,
    )


__all__ = [
    "build_segment_outcome_report",
    "write_problematic_segments_csv",
]
