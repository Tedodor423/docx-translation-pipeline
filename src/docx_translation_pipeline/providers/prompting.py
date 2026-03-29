from __future__ import annotations

import json
from typing import Iterable

from ..models import ProviderConfig, TranslationPromptBatch, TranslationRequest, TranslationRequestItem
from ..storage import stable_identifier

SYSTEM_PROMPT_TEMPLATE = """You translate highly technical railway documentation from Czech to Bulgarian.

Return only strict JSON.
Do not emit markdown, code fences, explanations, or extra keys.

Rules:
- Translate from Czech to Bulgarian.
- Preserve every placeholder token exactly as provided, with identical spelling and order.
- Visible text between FIELD, HYPERLINK, and BOOKMARK boundary placeholders is translatable; only the placeholders themselves are protected.
- Keep protected identifiers, device codes, project labels, screen labels, and do-not-translate strings unchanged.
- Keep only immutable international abbreviations unchanged.
- Replace Czech document-specific abbreviations and shorthands with their Bulgarian equivalents whenever the supplied terminology, abbreviation mappings, or glossary notes provide them.
- Respect the supplied terminology targets and avoid any forbidden alternatives when they apply.
- Apply any supplied global translation conventions in addition to segment-specific instructions.
- If a segment is risky or ambiguous, still return valid JSON and mark that segment with `needs_review=true`.
"""

USER_PROMPT_TEMPLATE = """Translate the following batch.

Output JSON shape:
{response_schema}

Batch payload JSON:
{request_payload}
"""

RESPONSE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["items"],
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "segment_id",
                    "translation",
                    "preserved_tokens",
                    "applied_terminology_entry_ids",
                    "issues",
                    "needs_review",
                ],
                "properties": {
                    "segment_id": {"type": "string"},
                    "translation": {"type": "string"},
                    "preserved_tokens": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "applied_terminology_entry_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "issues": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["code", "message", "severity"],
                            "properties": {
                                "code": {"type": "string"},
                                "message": {"type": "string"},
                                "severity": {
                                    "type": "string",
                                    "enum": ["info", "warning", "error"],
                                },
                            },
                        },
                    },
                    "needs_review": {"type": "boolean"},
                },
            },
        }
    },
}


def _serialize_terminology(item: TranslationRequestItem) -> list[dict[str, object]]:
    return [
        {
            "entry_id": entry.entry_id,
            "source_term": entry.source_term,
            "target_term": entry.target_term,
            "notes": entry.notes,
            "forbidden_alternatives": list(entry.forbidden_alternatives),
        }
        for entry in item.matched_terminology
    ]


def _serialize_protected_strings(item: TranslationRequestItem) -> list[dict[str, object]]:
    return [
        {
            "entry_id": entry.entry_id,
            "text": entry.text,
            "preserve_reason": entry.preserve_reason,
            "source_kind": entry.source_kind,
        }
        for entry in item.protected_strings
    ]


def _serialize_abbreviation_hints(item: TranslationRequestItem) -> list[dict[str, object]]:
    return [
        {
            "entry_id": entry.entry_id,
            "source_term": entry.source_term,
            "target_term": entry.target_term,
            "matched_text": entry.matched_text,
            "notes": entry.notes,
        }
        for entry in item.abbreviation_hints
    ]


def _batch_payload(
    request: TranslationRequest,
    batch_id: str,
    items: Iterable[TranslationRequestItem],
) -> dict[str, object]:
    batch_items = list(items)
    return {
        "request_id": request.request_id,
        "batch_id": batch_id,
        "source_language": request.source_language,
        "target_language": request.target_language,
        "global_translation_notes": list(request.metadata.get("global_translation_notes", [])),
        "global_annotation_glossary": list(request.metadata.get("annotation_glossary", [])),
        "segments": [
            {
                "segment_id": item.segment_id,
                "part_name": item.part_name,
                "source_text_with_tokens": item.source_text_with_tokens,
                "plain_source_text": item.plain_source_text,
                "previous_segment_text": item.previous_segment_text,
                "next_segment_text": item.next_segment_text,
                "chapter_section_hint": item.chapter_section_hint,
                "required_tokens": list(item.expected_tokens),
                "matched_terminology": _serialize_terminology(item),
                "abbreviation_hints": _serialize_abbreviation_hints(item),
                "protected_strings": _serialize_protected_strings(item),
                "translation_instructions": list(item.translation_instructions),
                "warnings": list(item.warnings),
            }
            for item in batch_items
        ],
    }


class JsonLLMPromptBuilder:
    def build_batches(
        self,
        request: TranslationRequest,
        *,
        provider_config: ProviderConfig,
    ) -> list[TranslationPromptBatch]:
        batches: list[TranslationPromptBatch] = []
        for batch_index, start_index in enumerate(range(0, len(request.items), request.batch_size)):
            batch_items = request.items[start_index : start_index + request.batch_size]
            segment_ids = [item.segment_id for item in batch_items]
            batch_id = stable_identifier(
                request.request_id,
                f"batch:{batch_index}",
                *segment_ids,
            )
            request_payload = _batch_payload(request, batch_id, batch_items)
            response_schema_json = json.dumps(RESPONSE_SCHEMA, ensure_ascii=False, indent=2, sort_keys=True)
            request_payload_json = json.dumps(request_payload, ensure_ascii=False, indent=2, sort_keys=True)
            batches.append(
                TranslationPromptBatch(
                    batch_id=batch_id,
                    request_id=request.request_id,
                    provider_kind=request.provider_kind,
                    model_name=provider_config.model_name,
                    source_language=request.source_language,
                    target_language=request.target_language,
                    segment_ids=segment_ids,
                    system_prompt=SYSTEM_PROMPT_TEMPLATE.strip(),
                    user_prompt=USER_PROMPT_TEMPLATE.format(
                        response_schema=response_schema_json,
                        request_payload=request_payload_json,
                    ).strip(),
                    request_payload=request_payload,
                    response_schema=RESPONSE_SCHEMA,
                    metadata={
                        "batch_index": batch_index,
                        "segment_count": len(batch_items),
                        "temperature": provider_config.temperature,
                    },
                )
            )
        return batches
