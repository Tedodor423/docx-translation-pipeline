from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from ..core.enums import RecommendedAction, SegmentOutcomeStatus
from ..models import (
    ProviderConfig,
    ReinsertionReport,
    RetryPassReport,
    RetryPassSummary,
    RetrySegmentAttemptRecord,
    Segment,
    SegmentOutcomeReport,
    TranslationProviderOutput,
    TranslationRequest,
    TranslationRequestItem,
    TranslationResult,
    TranslationSummary,
)
from ..providers import build_provider
from ..storage import stable_identifier
from .outcomes import build_segment_outcome_report
from .reinsertion import ReinsertionExecution, ReinsertionService


@dataclass(slots=True)
class RetryPassExecution:
    translation_result: TranslationResult
    reinsertion_execution: ReinsertionExecution
    outcome_report: SegmentOutcomeReport
    retry_report: RetryPassReport


class ReviewRetryService:
    def __init__(
        self,
        *,
        reinsertion_service: ReinsertionService | None = None,
    ) -> None:
        self._reinsertion = reinsertion_service or ReinsertionService()

    def retry_retriable_segments(
        self,
        *,
        package,
        segments: list[Segment],
        extraction_items,
        provider_config: ProviderConfig,
        translation_request: TranslationRequest,
        translation_result: TranslationResult,
        reinsertion_report: ReinsertionReport,
        outcome_report: SegmentOutcomeReport,
        output_docx: Path,
    ) -> RetryPassExecution | None:
        if provider_config.dry_run or provider_config.max_review_retries <= 0:
            return None

        current_translation_result = translation_result
        current_reinsertion_report = reinsertion_report
        current_outcome_report = outcome_report
        attempt_records: list[RetrySegmentAttemptRecord] = []
        recovered_segment_ids: set[str] = set()
        attempts_executed = 0
        notes: list[str] = []

        for attempt_index in range(1, provider_config.max_review_retries + 1):
            candidates = [
                record
                for record in current_outcome_report.segments
                if record.outcome_status == SegmentOutcomeStatus.REVIEW_REQUIRED
                and record.recommended_action == RecommendedAction.RETRY_AUTOMATIC
            ]
            if not candidates:
                if attempt_index == 1:
                    notes.append("No retry_automatic segments were present after the initial reinsertion outcome pass.")
                break

            retry_request = self._build_retry_request(
                translation_request=translation_request,
                candidates=candidates,
                attempt_index=attempt_index,
            )
            provider_output = build_provider(provider_config).translate(
                retry_request,
                provider_config=provider_config,
            )
            attempts_executed += 1

            previous_translation_by_segment = {item.segment_id: item for item in current_translation_result.items}
            merged_translation_result = self._merge_translation_results(
                base=current_translation_result,
                retry_output=provider_output,
            )
            reinsertion_execution = self._reinsertion.reinsert(
                package=package,
                segments=segments,
                extraction_items=extraction_items,
                translation_result=merged_translation_result,
                output_docx=output_docx,
            )
            updated_reinsertion_report, updated_outcome_report = build_segment_outcome_report(
                segments=segments,
                translation_result=merged_translation_result,
                reinsertion_report=reinsertion_execution.report,
                translation_request=translation_request,
            )

            changed = False
            recovered_this_round = 0
            updated_outcome_by_segment = {record.segment_id: record for record in updated_outcome_report.segments}
            retry_output_by_segment = {item.segment_id: item for item in provider_output.result.items}

            for previous_record in candidates:
                current_record = updated_outcome_by_segment[previous_record.segment_id]
                retry_item = retry_output_by_segment.get(previous_record.segment_id)
                previous_translation = previous_translation_by_segment.get(previous_record.segment_id)
                recovered = (
                    previous_record.outcome_status != SegmentOutcomeStatus.CLEAN_REINSERTED
                    and current_record.outcome_status == SegmentOutcomeStatus.CLEAN_REINSERTED
                )
                if recovered:
                    recovered_segment_ids.add(previous_record.segment_id)
                    recovered_this_round += 1

                if (
                    current_record.outcome_status != previous_record.outcome_status
                    or current_record.reason_code != previous_record.reason_code
                    or (
                        retry_item is not None
                        and previous_translation is not None
                        and retry_item.translation != previous_translation.translation
                    )
                ):
                    changed = True

                attempt_records.append(
                    RetrySegmentAttemptRecord(
                        segment_id=previous_record.segment_id,
                        attempt_index=attempt_index,
                        request_id=retry_request.request_id,
                        previous_outcome_status=previous_record.outcome_status or SegmentOutcomeStatus.REVIEW_REQUIRED,
                        previous_reason_code=previous_record.reason_code or previous_record.reason or "unknown",
                        final_outcome_status=current_record.outcome_status or SegmentOutcomeStatus.REVIEW_REQUIRED,
                        final_reason_code=current_record.reason_code or current_record.reason or "unknown",
                        recovered=recovered,
                        translation_needs_review=retry_item.needs_review if retry_item is not None else True,
                        translation_issue_codes=[issue.code for issue in (retry_item.issues if retry_item is not None else [])],
                        translation_text=retry_item.translation if retry_item is not None else None,
                        metadata={
                            "provider_batch_id": retry_item.provider_metadata.get("batch_id") if retry_item is not None else None,
                            "provider_attempt_index": retry_item.provider_metadata.get("attempt_index") if retry_item is not None else None,
                        },
                    )
                )

            current_translation_result = merged_translation_result
            current_reinsertion_report = updated_reinsertion_report
            current_outcome_report = updated_outcome_report

            if recovered_this_round == 0 and not changed:
                notes.append(
                    f"Retry pass stopped early after attempt {attempt_index} because no candidate outcome changed."
                )
                break

        final_reinsertion_report, final_outcome_report = self._apply_retry_history(
            reinsertion_report=current_reinsertion_report,
            outcome_report=current_outcome_report,
            attempt_records=attempt_records,
            recovered_segment_ids=recovered_segment_ids,
        )
        outcome_counts = Counter(
            record.outcome_status.value
            for record in final_outcome_report.segments
            if record.outcome_status is not None
        )
        summary = RetryPassSummary(
            attempts_executed=attempts_executed,
            attempted_segment_count=len({record.segment_id for record in attempt_records}),
            recovered_segment_count=len(recovered_segment_ids),
            remaining_review_required_count=outcome_counts.get(SegmentOutcomeStatus.REVIEW_REQUIRED.value, 0),
            hard_blocked_token_integrity_count=outcome_counts.get(SegmentOutcomeStatus.HARD_BLOCKED_TOKEN_INTEGRITY.value, 0),
            hard_blocked_structural_count=outcome_counts.get(SegmentOutcomeStatus.HARD_BLOCKED_STRUCTURAL.value, 0),
            notes=notes or ["Retry pass completed within the configured max_review_retries bound."],
        )
        retry_report = RetryPassReport(
            doc_id=package.doc_id,
            source_docx=str(package.source_path),
            output_docx=str(output_docx),
            max_review_retries=provider_config.max_review_retries,
            attempts=attempt_records,
            summary=summary,
            metadata={
                "recovered_segment_ids": sorted(recovered_segment_ids),
                "final_problematic_segment_ids": final_outcome_report.metadata.get("problematic_segment_ids", []),
                "final_retriable_segment_ids": final_outcome_report.metadata.get("retriable_segment_ids", []),
                "original_translation_request_id": translation_request.request_id,
                "final_translation_request_id": current_translation_result.request_id,
            },
        )
        return RetryPassExecution(
            translation_result=current_translation_result,
            reinsertion_execution=ReinsertionExecution(output_docx=output_docx, report=final_reinsertion_report),
            outcome_report=final_outcome_report,
            retry_report=retry_report,
        )

    def _build_retry_request(
        self,
        *,
        translation_request: TranslationRequest,
        candidates,
        attempt_index: int,
    ) -> TranslationRequest:
        candidate_by_segment = {record.segment_id: record for record in candidates}
        retry_items: list[TranslationRequestItem] = []
        for item in translation_request.items:
            candidate = candidate_by_segment.get(item.segment_id)
            if candidate is None:
                continue
            retry_items.append(
                item.model_copy(
                    update={
                        "translation_instructions": [
                            *item.translation_instructions,
                            "This segment is being retried because the previous translation was not accepted for reinsertion.",
                            "Preserve all placeholders exactly, do not report extra preserved tokens, and resolve the specific review issue if possible.",
                        ],
                        "warnings": [
                            *item.warnings,
                            f"Retry attempt {attempt_index}; previous reason code: {candidate.reason_code or candidate.reason}.",
                        ],
                        "metadata": {
                            **item.metadata,
                            "retry_attempt_index": attempt_index,
                            "previous_reason_code": candidate.reason_code or candidate.reason,
                            "previous_outcome_status": candidate.outcome_status.value if candidate.outcome_status is not None else None,
                        },
                    }
                )
            )

        return TranslationRequest(
            request_id=stable_identifier(
                "translation_review_retry",
                translation_request.request_id,
                str(attempt_index),
                *[item.segment_id for item in retry_items],
            ),
            provider_kind=translation_request.provider_kind,
            source_language=translation_request.source_language,
            target_language=translation_request.target_language,
            batch_size=translation_request.batch_size,
            dry_run=translation_request.dry_run,
            items=retry_items,
            metadata={
                **translation_request.metadata,
                "retry_attempt_index": attempt_index,
                "retry_mode": "review_retriable_only",
                "original_request_id": translation_request.request_id,
            },
        )

    def _merge_translation_results(
        self,
        *,
        base: TranslationResult,
        retry_output: TranslationProviderOutput,
    ) -> TranslationResult:
        retry_by_segment = {item.segment_id: item for item in retry_output.result.items}
        merged_items = [retry_by_segment.get(item.segment_id, item) for item in base.items]
        summary = base.summary
        if summary is not None:
            summary = TranslationSummary(
                batch_count=summary.batch_count + (retry_output.result.summary.batch_count if retry_output.result.summary is not None else 0),
                segment_count=len(merged_items),
                translated_count=sum(1 for item in merged_items if item.translation.strip()),
                needs_review_count=sum(1 for item in merged_items if item.needs_review),
                validation_failure_count=sum(
                    1
                    for item in merged_items
                    if any(issue.severity.value == "error" for issue in item.issues)
                ),
                retry_count=summary.retry_count + 1,
                dry_run=base.dry_run,
                issue_counts_by_code=dict(sorted(Counter(issue.code for item in merged_items for issue in item.issues).items())),
                notes=list(summary.notes),
            )
        return base.model_copy(
            update={
                "items": merged_items,
                "summary": summary,
                "metadata": {
                    **base.metadata,
                    "retry_pass_applied": True,
                    "retry_request_id": retry_output.request.request_id,
                    "retry_result_request_id": retry_output.result.request_id,
                },
            }
        )

    def _apply_retry_history(
        self,
        *,
        reinsertion_report: ReinsertionReport,
        outcome_report: SegmentOutcomeReport,
        attempt_records: list[RetrySegmentAttemptRecord],
        recovered_segment_ids: set[str],
    ) -> tuple[ReinsertionReport, SegmentOutcomeReport]:
        attempts_by_segment: dict[str, list[RetrySegmentAttemptRecord]] = {}
        for attempt in attempt_records:
            attempts_by_segment.setdefault(attempt.segment_id, []).append(attempt)

        updated_records = []
        for record in outcome_report.segments:
            attempts = attempts_by_segment.get(record.segment_id, [])
            metadata = dict(record.metadata)
            if attempts:
                metadata.update(
                    {
                        "original_reason_code": attempts[0].previous_reason_code,
                        "retry_attempt_count": len(attempts),
                        "final_reason_code": attempts[-1].final_reason_code,
                    }
                )
            update = {"metadata": metadata}
            if record.segment_id in recovered_segment_ids and record.outcome_status == SegmentOutcomeStatus.CLEAN_REINSERTED:
                update["outcome_status"] = SegmentOutcomeStatus.RECOVERED_AFTER_RETRY
                update["retriable"] = False
                update["recommended_action"] = RecommendedAction.LEAVE_UNCHANGED
            updated_records.append(record.model_copy(update=update))

        updated_reinsertion_segments = []
        updated_record_by_segment = {record.segment_id: record for record in updated_records}
        for record in reinsertion_report.segments:
            updated = updated_record_by_segment.get(record.segment_id)
            if updated is None:
                updated_reinsertion_segments.append(record)
                continue
            updated_reinsertion_segments.append(record.model_copy(update=updated.model_dump()))

        outcome_counts = Counter(
            record.outcome_status.value
            for record in updated_records
            if record.outcome_status is not None
        )
        unresolved_records = [
            record
            for record in updated_records
            if record.outcome_status not in {SegmentOutcomeStatus.CLEAN_REINSERTED, SegmentOutcomeStatus.RECOVERED_AFTER_RETRY}
        ]
        reason_code_counts = Counter(record.reason_code or record.reason or "unknown" for record in unresolved_records)
        recommended_action_counts = Counter(record.recommended_action.value for record in unresolved_records)
        problematic_segment_ids = [
            record.segment_id
            for record in unresolved_records
        ]
        retriable_segment_ids = [
            record.segment_id
            for record in updated_records
            if record.retriable
        ]

        updated_reinsertion_report = reinsertion_report.model_copy(
            update={
                "segments": updated_reinsertion_segments,
                "metadata": {
                    **reinsertion_report.metadata,
                    "recovered_segment_ids": sorted(recovered_segment_ids),
                    "retry_attempt_count": len(attempt_records),
                    "outcome_counts": dict(sorted(outcome_counts.items())),
                    "reason_code_counts": dict(sorted(reason_code_counts.items())),
                    "recommended_action_counts": dict(sorted(recommended_action_counts.items())),
                    "problematic_segment_ids": problematic_segment_ids,
                    "retriable_segment_ids": retriable_segment_ids,
                },
            }
        )
        updated_outcome_report = outcome_report.model_copy(
            update={
                "segments": updated_records,
                "summary": outcome_report.summary.model_copy(
                    update={
                        "problematic_segment_count": len(problematic_segment_ids),
                        "recovered_after_retry_count": len(recovered_segment_ids),
                        "unresolved_after_retry_count": len(problematic_segment_ids),
                        "retriable_segment_count": len(retriable_segment_ids),
                        "outcome_counts": dict(sorted(outcome_counts.items())),
                        "reason_code_counts": dict(sorted(reason_code_counts.items())),
                        "recommended_action_counts": dict(sorted(recommended_action_counts.items())),
                    }
                ),
                "metadata": {
                    **outcome_report.metadata,
                    "recovered_segment_ids": sorted(recovered_segment_ids),
                    "retry_attempt_count": len(attempt_records),
                    "problematic_segment_ids": problematic_segment_ids,
                    "retriable_segment_ids": retriable_segment_ids,
                },
            }
        )
        return updated_reinsertion_report, updated_outcome_report


__all__ = ["ReviewRetryService", "RetryPassExecution"]
