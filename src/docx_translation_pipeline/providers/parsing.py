from __future__ import annotations

import json
from dataclasses import dataclass

from pydantic import Field, ValidationError

from ..core.enums import IssueSeverity
from ..exceptions import PipelineError
from ..models import (
    TranslationIssue,
    TranslationRequestItem,
    TranslationResultItem,
)
from ..core.types import JsonDict, PipelineBaseModel
from .tokens import extract_placeholder_tokens


class _ProviderResponseItem(PipelineBaseModel):
    segment_id: str
    translation: str
    preserved_tokens: list[str] = Field(default_factory=list)
    applied_terminology_entry_ids: list[str] = Field(default_factory=list)
    issues: list[TranslationIssue] = Field(default_factory=list)
    needs_review: bool = False
    provider_metadata: JsonDict = Field(default_factory=dict)


class _ProviderResponseEnvelope(PipelineBaseModel):
    items: list[_ProviderResponseItem] = Field(default_factory=list)


_NON_BLOCKING_REVIEW_CODES = {
    "translation_result.non_railway_content",
    "translation_result.ambiguous_label",
}


class BatchValidationError(PipelineError):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        issues: list[TranslationIssue] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.issues = issues or []


@dataclass(slots=True)
class ParsedBatch:
    items: list[TranslationResultItem]


class JsonTranslationResponseParser:
    def parse_batch(
        self,
        *,
        raw_text: str,
        batch_id: str,
        request_items: list[TranslationRequestItem],
        attempt_index: int,
    ) -> ParsedBatch:
        envelope = self._parse_json(raw_text)
        response_items = self._validate_expected_segments(
            envelope=envelope,
            request_items=request_items,
        )

        translated_items = [
            self._build_result_item(
                batch_id=batch_id,
                request_item=request_item,
                response_item=response_items[request_item.segment_id],
                attempt_index=attempt_index,
            )
            for request_item in request_items
        ]
        return ParsedBatch(items=translated_items)

    def _parse_json(self, raw_text: str) -> _ProviderResponseEnvelope:
        try:
            payload = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise BatchValidationError(
                "provider.invalid_json",
                f"Provider output is not valid JSON: {exc.msg}",
                issues=[
                    TranslationIssue(
                        code="provider.invalid_json",
                        message=f"Provider output is not valid JSON: {exc.msg}",
                        severity=IssueSeverity.ERROR,
                        metadata={"lineno": exc.lineno, "colno": exc.colno},
                    )
                ],
            ) from exc

        try:
            return _ProviderResponseEnvelope.model_validate(payload)
        except ValidationError as exc:
            raise BatchValidationError(
                "provider.schema_validation_failed",
                f"Provider output does not match the expected JSON schema: {exc}",
                issues=[
                    TranslationIssue(
                        code="provider.schema_validation_failed",
                        message="Provider output does not match the expected JSON schema.",
                        severity=IssueSeverity.ERROR,
                    )
                ],
            ) from exc

    def _validate_expected_segments(
        self,
        *,
        envelope: _ProviderResponseEnvelope,
        request_items: list[TranslationRequestItem],
    ) -> dict[str, _ProviderResponseItem]:
        expected_ids = [item.segment_id for item in request_items]
        seen_ids: set[str] = set()
        mapped: dict[str, _ProviderResponseItem] = {}

        for item in envelope.items:
            if item.segment_id in seen_ids:
                raise BatchValidationError(
                    "provider.duplicate_segment_id",
                    f"Provider output returned duplicate segment_id '{item.segment_id}'.",
                    issues=[
                        TranslationIssue(
                            code="provider.duplicate_segment_id",
                            message=f"Provider output returned duplicate segment_id '{item.segment_id}'.",
                            severity=IssueSeverity.ERROR,
                        )
                    ],
                )
            seen_ids.add(item.segment_id)
            mapped[item.segment_id] = item

        missing_ids = [segment_id for segment_id in expected_ids if segment_id not in mapped]
        unexpected_ids = [segment_id for segment_id in mapped if segment_id not in expected_ids]
        if missing_ids or unexpected_ids:
            raise BatchValidationError(
                "provider.segment_set_mismatch",
                "Provider output segment identifiers do not match the requested batch.",
                issues=[
                    TranslationIssue(
                        code="provider.segment_set_mismatch",
                        message="Provider output segment identifiers do not match the requested batch.",
                        severity=IssueSeverity.ERROR,
                        metadata={
                            "missing_segment_ids": missing_ids,
                            "unexpected_segment_ids": unexpected_ids,
                        },
                    )
                ],
            )

        return mapped

    def _build_result_item(
        self,
        *,
        batch_id: str,
        request_item: TranslationRequestItem,
        response_item: _ProviderResponseItem,
        attempt_index: int,
    ) -> TranslationResultItem:
        issues = list(response_item.issues)

        if not response_item.translation.strip():
            issues.append(
                TranslationIssue(
                    code="translation.empty",
                    message="Provider returned an empty translation string.",
                    severity=IssueSeverity.ERROR,
                )
            )

        if request_item.warnings:
            issues.append(
                TranslationIssue(
                    code="context.segment_warning",
                    message="The source segment was already marked as risky before translation.",
                    severity=IssueSeverity.WARNING,
                    metadata={"warnings": list(request_item.warnings)},
                )
            )

        expected_tokens = list(request_item.expected_tokens)
        actual_tokens = extract_placeholder_tokens(response_item.translation)
        if response_item.preserved_tokens != expected_tokens:
            issues.append(
                TranslationIssue(
                    code="tokens.reported_mismatch",
                    message="The provider-reported preserved_tokens do not match the required placeholder sequence.",
                    severity=IssueSeverity.ERROR,
                    metadata={
                        "expected_tokens": expected_tokens,
                        "reported_tokens": list(response_item.preserved_tokens),
                    },
                )
            )

        if actual_tokens != expected_tokens:
            issues.append(
                TranslationIssue(
                    code="tokens.translation_mismatch",
                    message="The translated text does not preserve the required placeholder tokens exactly.",
                    severity=IssueSeverity.ERROR,
                    metadata={
                        "expected_tokens": expected_tokens,
                        "actual_tokens": actual_tokens,
                    },
                )
            )

        if response_item.preserved_tokens and response_item.preserved_tokens != actual_tokens:
            issues.append(
                TranslationIssue(
                    code="tokens.report_translation_disagree",
                    message="The provider-reported preserved_tokens differ from the placeholders found in the translation text.",
                    severity=IssueSeverity.WARNING,
                    metadata={
                        "reported_tokens": list(response_item.preserved_tokens),
                        "actual_tokens": actual_tokens,
                    },
                )
            )

        translation_text = response_item.translation
        translation_folded = translation_text.casefold()
        for protected_match in request_item.protected_strings:
            if protected_match.token_ids:
                continue
            expected_text = protected_match.text
            if not expected_text:
                continue
            if protected_match.case_sensitive:
                present = expected_text in translation_text
            else:
                present = expected_text.casefold() in translation_folded
            if not present:
                issues.append(
                    TranslationIssue(
                        code="protected_string.missing_from_translation",
                        message="A protected or do-not-translate string is missing from the translation output.",
                        severity=IssueSeverity.ERROR,
                        metadata={
                            "entry_id": protected_match.entry_id,
                            "text": expected_text,
                            "source_kind": protected_match.source_kind,
                        },
                    )
                )

        allowed_terminology = {entry.entry_id: entry for entry in request_item.matched_terminology}
        unknown_terminology_ids = [
            entry_id
            for entry_id in response_item.applied_terminology_entry_ids
            if entry_id not in allowed_terminology
        ]
        if unknown_terminology_ids:
            issues.append(
                TranslationIssue(
                    code="terminology.unknown_entry_id",
                    message="The provider referenced terminology entries that were not supplied for this segment.",
                    severity=IssueSeverity.ERROR,
                    metadata={"unknown_entry_ids": unknown_terminology_ids},
                )
            )

        for entry_id in response_item.applied_terminology_entry_ids:
            entry = allowed_terminology.get(entry_id)
            if entry is None:
                continue
            if entry.target_term.casefold() not in translation_folded:
                issues.append(
                    TranslationIssue(
                        code="terminology.reported_entry_not_found",
                        message="The provider claimed to apply a terminology entry whose target term is not visible in the translation.",
                        severity=IssueSeverity.WARNING,
                        metadata={
                            "entry_id": entry.entry_id,
                            "target_term": entry.target_term,
                        },
                    )
                )

        for entry in request_item.matched_terminology:
            if entry.source_term == entry.target_term:
                continue
            source_folded = entry.source_term.casefold()
            target_folded = entry.target_term.casefold()
            if source_folded in translation_folded and target_folded not in translation_folded:
                issues.append(
                    TranslationIssue(
                        code="terminology.source_term_still_present",
                        message="A glossary source term still appears in the translation without the expected target term.",
                        severity=IssueSeverity.WARNING,
                        metadata={
                            "entry_id": entry.entry_id,
                            "source_term": entry.source_term,
                            "target_term": entry.target_term,
                        },
                    )
                )

        if (
            any(token.startswith("{{FIELD_") for token in expected_tokens)
            and request_item.plain_source_text
            and request_item.plain_source_text.strip()
        ):
            source_plain_folded = request_item.plain_source_text.casefold()
            if source_plain_folded in translation_folded:
                issues.append(
                    TranslationIssue(
                        code="field_display_text.source_still_present",
                        message="Field-result visible text still appears unchanged in the translation and should be checked.",
                        severity=IssueSeverity.WARNING,
                        metadata={"source_text": request_item.plain_source_text},
                    )
                )

        normalized_issue_codes = {_normalized_issue_code(issue.code) for issue in issues}
        review_only_non_blocking = bool(normalized_issue_codes) and all(
            code in _NON_BLOCKING_REVIEW_CODES for code in normalized_issue_codes
        )
        needs_review = any(issue.severity == IssueSeverity.ERROR for issue in issues) or (
            response_item.needs_review and not review_only_non_blocking
        )

        return TranslationResultItem(
            segment_id=request_item.segment_id,
            translation=response_item.translation,
            preserved_tokens=actual_tokens,
            applied_terminology_entry_ids=list(response_item.applied_terminology_entry_ids),
            issues=issues,
            needs_review=needs_review,
            provider_metadata={
                "batch_id": batch_id,
                "attempt_index": attempt_index,
                **response_item.provider_metadata,
            },
        )


def _normalized_issue_code(code: str) -> str:
    normalized = code.strip().lower()
    if normalized.startswith(("translation_result.", "translation.", "reinsertion.", "review.")):
        return normalized
    return f"translation_result.{normalized}"
