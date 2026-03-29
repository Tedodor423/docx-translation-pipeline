from __future__ import annotations

import logging
from collections import Counter

from ..core.enums import IssueSeverity, ProviderKind
from ..models import (
    ProviderConfig,
    TranslationAttempt,
    TranslationIssue,
    TranslationProviderOutput,
    TranslationRequest,
    TranslationRequestItem,
    TranslationResult,
    TranslationResultItem,
    TranslationSummary,
)
from .base import TranslationProvider
from .parsing import BatchValidationError, JsonTranslationResponseParser
from .prompting import JsonLLMPromptBuilder
from .transport import LLMTransport, TransportExecutionError, build_transport

LOGGER = logging.getLogger(__name__)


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

        request_items_by_segment = {item.segment_id: item for item in request.items}
        for prompt in prompts:
            batch_request_items = [request_items_by_segment[segment_id] for segment_id in prompt.segment_ids]
            batch_items, batch_attempts = self._translate_batch(
                prompt=prompt,
                request_items=batch_request_items,
                provider_config=provider_config,
                transport=transport,
            )
            attempts.extend(batch_attempts)
            results.extend(batch_items)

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
        prompt,
        request_items: list[TranslationRequestItem],
        provider_config: ProviderConfig,
        transport: LLMTransport,
    ) -> tuple[list[TranslationResultItem], list[TranslationAttempt]]:
        attempts: list[TranslationAttempt] = []
        last_error: BatchValidationError | None = None
        max_attempts = provider_config.max_retries + 1

        for attempt_index in range(1, max_attempts + 1):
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
                        metadata=dict(exc.metadata),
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

        return self._failed_items(
            request_items=request_items,
            batch_id=prompt.batch_id,
            attempt_count=len(attempts),
            failure=last_error,
        ), attempts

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
        return summary
