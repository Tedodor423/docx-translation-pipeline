from __future__ import annotations

import logging
import sys
import time
from collections import Counter
from typing import Sequence

from ..core.enums import IssueSeverity, ProviderKind
from ..models import (
    ProviderConfig,
    TranslationAttempt,
    TranslationIssue,
    TranslationProviderOutput,
    TranslationPromptBatch,
    TranslationRequest,
    TranslationRequestItem,
    TranslationResult,
    TranslationResultItem,
    TranslationSummary,
)
from ..storage import stable_identifier
from .base import TranslationProvider
from .parsing import BatchValidationError, JsonTranslationResponseParser
from .prompting import JsonLLMPromptBuilder
from .transport import LLMTransport, TransportExecutionError, build_transport

LOGGER = logging.getLogger(__name__)
_MAX_TIMEOUT_SPLIT_DEPTH = 3


class _TranslationProgressBar:
    def __init__(
        self,
        *,
        total_batches: int,
        total_segments: int,
        enabled: bool = True,
    ) -> None:
        self._total_batches = max(total_batches, 0)
        self._total_segments = max(total_segments, 0)
        self._enabled = enabled and self._total_batches > 0
        self._interactive = self._enabled and hasattr(sys.stderr, "isatty") and sys.stderr.isatty()
        self._completed_batches = 0
        self._completed_segments = 0
        self._started_at = time.monotonic()
        self._completed_batch_duration_total = 0.0
        self._active_batch_index: int | None = None
        self._active_batch_started_at: float | None = None
        self._last_render_length = 0

    def start_batch(
        self,
        *,
        batch_index: int,
        batch_segment_count: int,
        attempt_index: int,
        max_attempts: int,
    ) -> None:
        if not self._enabled:
            return
        if self._active_batch_index != batch_index:
            self._active_batch_index = batch_index
            self._active_batch_started_at = time.monotonic()
        self._render(
            batch_index=batch_index,
            batch_segment_count=batch_segment_count,
            attempt_index=attempt_index,
            max_attempts=max_attempts,
        )

    def finish_batch(self, *, batch_segment_count: int) -> None:
        if not self._enabled:
            return
        if self._active_batch_started_at is not None:
            self._completed_batch_duration_total += max(time.monotonic() - self._active_batch_started_at, 0.0)
        self._active_batch_index = None
        self._active_batch_started_at = None
        self._completed_batches += 1
        self._completed_segments += batch_segment_count
        self._render()

    def close(self) -> None:
        if not self._enabled:
            return
        self._completed_batches = self._total_batches
        self._completed_segments = self._total_segments
        self._render(final=True)

    def _render(
        self,
        *,
        batch_index: int | None = None,
        batch_segment_count: int | None = None,
        attempt_index: int | None = None,
        max_attempts: int | None = None,
        final: bool = False,
    ) -> None:
        now = time.monotonic()
        ratio = 1.0 if self._total_batches == 0 else min(self._completed_batches / self._total_batches, 1.0)
        width = 24
        filled = width if final else int(ratio * width)
        bar = "#" * filled + "-" * (width - filled)
        elapsed_seconds = int(max(now - self._started_at, 0))
        eta_text = self._estimate_eta(now=now, final=final)
        status = (
            f"LLM batches [{bar}] "
            f"{self._completed_batches}/{self._total_batches} "
            f"segments {self._completed_segments}/{self._total_segments} "
            f"elapsed {self._format_duration(elapsed_seconds)} "
            f"eta {eta_text}"
        )
        if batch_index is not None and batch_segment_count is not None and attempt_index is not None and max_attempts is not None:
            status += (
                f" | active batch {batch_index + 1}/{self._total_batches}"
                f" ({batch_segment_count} segs)"
                f" attempt {attempt_index}/{max_attempts}"
            )
        if final:
            status += " | done"

        if self._interactive:
            padded = status
            if len(padded) < self._last_render_length:
                padded += " " * (self._last_render_length - len(padded))
            sys.stderr.write("\r" + padded)
            if final:
                sys.stderr.write("\n")
            sys.stderr.flush()
            self._last_render_length = len(status)
            return

        if final:
            sys.stderr.write(status + "\n")
            sys.stderr.flush()

    def _estimate_eta(self, *, now: float, final: bool) -> str:
        if final:
            return "0s"
        remaining_batches = self._total_batches - self._completed_batches
        if remaining_batches <= 0:
            return "0s"
        if self._completed_batches <= 0:
            return "?"

        average_batch_duration = self._completed_batch_duration_total / self._completed_batches
        eta_seconds = average_batch_duration * remaining_batches
        if self._active_batch_started_at is not None and remaining_batches > 0:
            current_batch_elapsed = max(now - self._active_batch_started_at, 0.0)
            eta_seconds = current_batch_elapsed + average_batch_duration * max(remaining_batches - 1, 0)
        return self._format_duration(int(max(eta_seconds, 0.0)))

    @staticmethod
    def _format_duration(total_seconds: int) -> str:
        seconds = max(int(total_seconds), 0)
        hours, remainder = divmod(seconds, 3600)
        minutes, secs = divmod(remainder, 60)
        if hours > 0:
            return f"{hours}h{minutes:02d}m{secs:02d}s"
        if minutes > 0:
            return f"{minutes}m{secs:02d}s"
        return f"{secs}s"


class JsonLLMTranslationProvider(TranslationProvider):
    def __init__(
        self,
        *,
        prompt_builder: JsonLLMPromptBuilder | None = None,
        parser: JsonTranslationResponseParser | None = None,
        transport: LLMTransport | None = None,
    ) -> None:
        self._prompt_builder = prompt_builder or JsonLLMPromptBuilder()
        self._parser = parser or JsonTranslationResponseParser()
        self._transport = transport

    def translate(
        self,
        request: TranslationRequest,
        *,
        provider_config: ProviderConfig,
    ) -> TranslationProviderOutput:
        prompts = self._prompt_builder.build_batches(request, provider_config=provider_config)
        if provider_config.dry_run:
            items = self._dry_run_items(request.items)
            summary = self._build_summary(
                items=items,
                prompts=prompts,
                attempts=[],
                dry_run=True,
            )
            result = TranslationResult(
                request_id=request.request_id,
                provider_kind=ProviderKind.LLM_JSON,
                items=items,
                dry_run=True,
                summary=summary,
                metadata={
                    "model_name": provider_config.model_name,
                    "transport": "dry_run",
                    "doc_id": request.metadata.get("doc_id"),
                    "source_docx": request.metadata.get("source_docx"),
                },
            )
            return TranslationProviderOutput(request=request, prompts=prompts, attempts=[], result=result)

        transport = self._transport or build_transport(provider_config)
        attempts: list[TranslationAttempt] = []
        results: list[TranslationResultItem] = []
        progress = _TranslationProgressBar(
            total_batches=len(prompts),
            total_segments=len(request.items),
            enabled=not provider_config.dry_run,
        )

        request_items_by_segment = {item.segment_id: item for item in request.items}
        for batch_index, prompt in enumerate(prompts):
            batch_request_items = [request_items_by_segment[segment_id] for segment_id in prompt.segment_ids]
            batch_items, batch_attempts = self._translate_batch(
                request=request,
                prompt=prompt,
                request_items=batch_request_items,
                provider_config=provider_config,
                transport=transport,
                batch_index=batch_index,
                progress=progress,
                split_depth=0,
            )
            attempts.extend(batch_attempts)
            results.extend(batch_items)
            progress.finish_batch(batch_segment_count=len(batch_request_items))

        progress.close()

        summary = self._build_summary(
            items=results,
            prompts=prompts,
            attempts=attempts,
            dry_run=False,
        )
        result = TranslationResult(
            request_id=request.request_id,
            provider_kind=ProviderKind.LLM_JSON,
            items=results,
            dry_run=False,
            summary=summary,
            metadata={
                "model_name": provider_config.model_name,
                "transport": transport.name,
                "doc_id": request.metadata.get("doc_id"),
                "source_docx": request.metadata.get("source_docx"),
            },
        )
        return TranslationProviderOutput(request=request, prompts=prompts, attempts=attempts, result=result)

    def _translate_batch(
        self,
        *,
        request: TranslationRequest,
        prompt,
        request_items: list[TranslationRequestItem],
        provider_config: ProviderConfig,
        transport: LLMTransport,
        batch_index: int,
        progress: _TranslationProgressBar,
        split_depth: int,
    ) -> tuple[list[TranslationResultItem], list[TranslationAttempt]]:
        attempts: list[TranslationAttempt] = []
        last_error: BatchValidationError | None = None
        max_attempts = provider_config.max_retries + 1

        for attempt_index in range(1, max_attempts + 1):
            progress.start_batch(
                batch_index=batch_index,
                batch_segment_count=len(request_items),
                attempt_index=attempt_index,
                max_attempts=max_attempts,
            )
            try:
                raw_response_text = transport.complete(prompt, provider_config=provider_config)
            except TransportExecutionError as exc:
                LOGGER.warning(
                    "Batch %s attempt %d/%d failed at transport layer: %s",
                    prompt.batch_id,
                    attempt_index,
                    max_attempts,
                    exc,
                )
                transport_failure = BatchValidationError(
                    exc.code,
                    str(exc),
                    issues=[exc.to_issue()],
                )
                attempts.append(
                    TranslationAttempt(
                        batch_id=prompt.batch_id,
                        attempt_index=attempt_index,
                        provider_kind=ProviderKind.LLM_JSON,
                        transport=transport.name,
                        segment_ids=list(prompt.segment_ids),
                        success=False,
                        error_code=exc.code,
                        error_message=str(exc),
                        issues=[exc.to_issue()],
                        metadata={
                            **dict(prompt.metadata),
                            **dict(exc.metadata),
                        },
                    )
                )
                last_error = transport_failure
                if not exc.retriable:
                    break
                continue
            try:
                parsed = self._parser.parse_batch(
                    raw_text=raw_response_text,
                    batch_id=prompt.batch_id,
                    request_items=request_items,
                    attempt_index=attempt_index,
                )
            except BatchValidationError as exc:
                LOGGER.warning(
                    "Batch %s attempt %d/%d failed validation: %s",
                    prompt.batch_id,
                    attempt_index,
                    max_attempts,
                    exc,
                )
                attempts.append(
                    TranslationAttempt(
                        batch_id=prompt.batch_id,
                        attempt_index=attempt_index,
                        provider_kind=ProviderKind.LLM_JSON,
                        transport=transport.name,
                        segment_ids=list(prompt.segment_ids),
                        success=False,
                        error_code=exc.code,
                        error_message=str(exc),
                        raw_response_text=raw_response_text,
                        issues=list(exc.issues),
                        metadata=dict(prompt.metadata),
                    )
                )
                last_error = exc
                continue

            attempts.append(
                TranslationAttempt(
                    batch_id=prompt.batch_id,
                    attempt_index=attempt_index,
                    provider_kind=ProviderKind.LLM_JSON,
                    transport=transport.name,
                    segment_ids=list(prompt.segment_ids),
                    success=True,
                    raw_response_text=raw_response_text,
                    metadata=dict(prompt.metadata),
                )
            )
            return parsed.items, attempts

        if last_error is None:
            last_error = BatchValidationError(
                "provider.no_attempts",
                "No provider attempts were executed for the translation batch.",
                issues=[
                    TranslationIssue(
                        code="provider.no_attempts",
                        message="No provider attempts were executed for the translation batch.",
                        severity=IssueSeverity.ERROR,
                    )
                ],
            )

        if self._should_split_after_timeout(
            failure=last_error,
            request_items=request_items,
            split_depth=split_depth,
        ):
            LOGGER.warning(
                "Batch %s exhausted retries due to timeout; splitting %d segment(s) at depth %d.",
                prompt.batch_id,
                len(request_items),
                split_depth + 1,
            )
            split_items, split_attempts = self._translate_split_batches(
                request=request,
                parent_prompt=prompt,
                request_items=request_items,
                provider_config=provider_config,
                transport=transport,
                batch_index=batch_index,
                progress=progress,
                split_depth=split_depth + 1,
            )
            return split_items, attempts + split_attempts

        return self._failed_items(
            request_items=request_items,
            batch_id=prompt.batch_id,
            attempt_count=len(attempts),
            failure=last_error,
        ), attempts

    def _translate_split_batches(
        self,
        *,
        request: TranslationRequest,
        parent_prompt: TranslationPromptBatch,
        request_items: Sequence[TranslationRequestItem],
        provider_config: ProviderConfig,
        transport: LLMTransport,
        batch_index: int,
        progress: _TranslationProgressBar,
        split_depth: int,
    ) -> tuple[list[TranslationResultItem], list[TranslationAttempt]]:
        midpoint = len(request_items) // 2
        child_groups = [
            list(request_items[:midpoint]),
            list(request_items[midpoint:]),
        ]
        results: list[TranslationResultItem] = []
        attempts: list[TranslationAttempt] = []

        for child_index, child_request_items in enumerate(group for group in child_groups if group):
            child_prompt = self._build_split_prompt(
                request=request,
                parent_prompt=parent_prompt,
                request_items=child_request_items,
                provider_config=provider_config,
                split_depth=split_depth,
                child_index=child_index,
            )
            child_items, child_attempts = self._translate_batch(
                request=request,
                prompt=child_prompt,
                request_items=child_request_items,
                provider_config=provider_config,
                transport=transport,
                batch_index=batch_index,
                progress=progress,
                split_depth=split_depth,
            )
            results.extend(child_items)
            attempts.extend(child_attempts)

        results_by_segment_id = {item.segment_id: item for item in results}
        ordered_results = [results_by_segment_id[item.segment_id] for item in request_items]
        return ordered_results, attempts

    def _build_split_prompt(
        self,
        *,
        request: TranslationRequest,
        parent_prompt: TranslationPromptBatch,
        request_items: Sequence[TranslationRequestItem],
        provider_config: ProviderConfig,
        split_depth: int,
        child_index: int,
    ) -> TranslationPromptBatch:
        split_request = request.model_copy(
            update={
                "items": list(request_items),
                "batch_size": len(request_items),
            }
        )
        child_prompt = self._prompt_builder.build_batches(split_request, provider_config=provider_config)[0]
        return child_prompt.model_copy(
            update={
                "batch_id": stable_identifier(
                    parent_prompt.batch_id,
                    f"split-depth:{split_depth}",
                    f"child:{child_index}",
                    *child_prompt.segment_ids,
                ),
                "metadata": {
                    **dict(child_prompt.metadata),
                    "parent_batch_id": parent_prompt.batch_id,
                    "split_depth": split_depth,
                    "split_child_index": child_index,
                    "timeout_split": True,
                    "original_batch_id": parent_prompt.metadata.get("original_batch_id", parent_prompt.batch_id),
                },
            }
        )

    def _should_split_after_timeout(
        self,
        *,
        failure: BatchValidationError,
        request_items: Sequence[TranslationRequestItem],
        split_depth: int,
    ) -> bool:
        return (
            failure.code == "transport.timeout"
            and len(request_items) > 1
            and split_depth < _MAX_TIMEOUT_SPLIT_DEPTH
        )

    def _dry_run_items(self, request_items: list[TranslationRequestItem]) -> list[TranslationResultItem]:
        items: list[TranslationResultItem] = []
        for request_item in request_items:
            issues = [
                TranslationIssue(
                    code="provider.dry_run",
                    message="Dry-run mode wrote prompts only and did not call a translation backend.",
                    severity=IssueSeverity.INFO,
                )
            ]
            if request_item.warnings:
                issues.append(
                    TranslationIssue(
                        code="context.segment_warning",
                        message="The source segment was already marked as risky before translation.",
                        severity=IssueSeverity.WARNING,
                        metadata={"warnings": list(request_item.warnings)},
                    )
                )
            items.append(
                TranslationResultItem(
                    segment_id=request_item.segment_id,
                    translation="",
                    preserved_tokens=[],
                    applied_terminology_entry_ids=[],
                    issues=issues,
                    needs_review=True,
                    provider_metadata={"mode": "dry_run"},
                )
            )
        return items

    def _failed_items(
        self,
        *,
        request_items: list[TranslationRequestItem],
        batch_id: str,
        attempt_count: int,
        failure: BatchValidationError,
    ) -> list[TranslationResultItem]:
        base_issues = list(failure.issues) + [
            TranslationIssue(
                code="provider.retry_exhausted",
                message="The translation batch failed validation after all retry attempts were exhausted.",
                severity=IssueSeverity.ERROR,
                metadata={"attempt_count": attempt_count},
            )
        ]
        items: list[TranslationResultItem] = []
        for request_item in request_items:
            issues = list(base_issues)
            if request_item.warnings:
                issues.append(
                    TranslationIssue(
                        code="context.segment_warning",
                        message="The source segment was already marked as risky before translation.",
                        severity=IssueSeverity.WARNING,
                        metadata={"warnings": list(request_item.warnings)},
                    )
                )
            items.append(
                TranslationResultItem(
                    segment_id=request_item.segment_id,
                    translation="",
                    preserved_tokens=[],
                    applied_terminology_entry_ids=[],
                    issues=issues,
                    needs_review=True,
                    provider_metadata={
                        "batch_id": batch_id,
                        "attempt_count": attempt_count,
                    },
                )
            )
        return items

    def _build_summary(
        self,
        *,
        items: list[TranslationResultItem],
        prompts,
        attempts: list[TranslationAttempt],
        dry_run: bool,
    ) -> TranslationSummary:
        issue_counter: Counter[str] = Counter()
        for item in items:
            issue_counter.update(issue.code for issue in item.issues)

        validation_failure_count = sum(
            1
            for item in items
            if any(issue.severity == IssueSeverity.ERROR for issue in item.issues)
        )
        retry_count = sum(1 for attempt in attempts if attempt.attempt_index > 1)

        summary = TranslationSummary(
            batch_count=len(prompts),
            segment_count=len(items),
            translated_count=sum(1 for item in items if item.translation.strip()),
            needs_review_count=sum(1 for item in items if item.needs_review),
            validation_failure_count=validation_failure_count,
            retry_count=retry_count,
            dry_run=dry_run,
            issue_counts_by_code=dict(sorted(issue_counter.items())),
        )
        if dry_run:
            summary.notes.append("Dry-run mode produced prompts and placeholder review records only.")
        if any(attempt.metadata.get("timeout_split") for attempt in attempts):
            summary.notes.append("At least one translation batch was split into smaller child batches after transport timeouts.")
        return summary
