from __future__ import annotations

from ..models import (
    ProviderConfig,
    TranslationContextBundle,
    TranslationRequest,
    TranslationRequestItem,
)
from ..storage import stable_identifier
from .tokens import extract_placeholder_tokens


def build_translation_request(
    bundle: TranslationContextBundle,
    *,
    provider_config: ProviderConfig,
) -> TranslationRequest:
    items = [
        TranslationRequestItem(
            segment_id=context_item.segment_id,
            part_name=context_item.part_name,
            source_text_with_tokens=context_item.source_text_with_tokens,
            plain_source_text=context_item.plain_source_text,
            previous_segment_text=context_item.previous_segment_text,
            next_segment_text=context_item.next_segment_text,
            chapter_section_hint=context_item.chapter_section_hint,
            matched_terminology=sorted(
                context_item.matched_terminology,
                key=lambda entry: (entry.match_start, entry.match_end, entry.entry_id),
            ),
            abbreviation_hints=sorted(
                context_item.abbreviation_hints,
                key=lambda entry: (entry.match_start, entry.match_end, entry.entry_id),
            ),
            protected_strings=sorted(
                context_item.protected_strings,
                key=lambda entry: (
                    entry.match_start if entry.match_start is not None else -1,
                    entry.match_end if entry.match_end is not None else -1,
                    entry.entry_id,
                ),
            ),
            translation_instructions=list(context_item.translation_instructions),
            warnings=list(context_item.warnings),
            expected_tokens=extract_placeholder_tokens(context_item.source_text_with_tokens),
            metadata={
                "block_id": context_item.block_id,
                **context_item.metadata,
            },
        )
        for context_item in bundle.items
    ]

    request_id = stable_identifier(
        "translation_request",
        provider_config.kind.value,
        bundle.source_language,
        bundle.target_language,
        *[
            f"{item.segment_id}\x1e{item.source_text_with_tokens}"
            for item in items
        ],
    )

    return TranslationRequest(
        request_id=request_id,
        provider_kind=provider_config.kind,
        source_language=bundle.source_language,
        target_language=bundle.target_language,
        batch_size=provider_config.batch_size,
        dry_run=provider_config.dry_run,
        items=items,
        metadata={
            "doc_id": bundle.metadata.get("doc_id"),
            "source_docx": bundle.metadata.get("source_docx"),
            "context_count": bundle.summary.context_count,
            "loaded_terminology_count": bundle.summary.loaded_terminology_count,
            "loaded_protected_term_count": bundle.summary.loaded_protected_term_count,
            "loaded_abbreviation_count": bundle.summary.loaded_abbreviation_count,
            "global_translation_notes": list(bundle.resources.translation_notes),
            "annotation_glossary": [
                entry.model_dump(mode="json")
                for entry in bundle.resources.annotation_glossary
            ],
            "bundle_metadata": bundle.metadata,
        },
    )
