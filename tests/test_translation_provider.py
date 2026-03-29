from __future__ import annotations

import json

from docx_translation_pipeline.core.enums import ProviderKind
from docx_translation_pipeline.models import (
    ContextBuildSummary,
    MatchedTerminologyEntry,
    ProviderConfig,
    TranslationContextBundle,
    TranslationContextPackage,
)
from docx_translation_pipeline.providers import build_provider, build_translation_request_from_bundle
from docx_translation_pipeline.providers.prompting import JsonLLMPromptBuilder


def _context_bundle() -> TranslationContextBundle:
    return TranslationContextBundle(
        source_language="cs",
        target_language="bg",
        summary=ContextBuildSummary(segment_count=1, context_count=1),
        items=[
            TranslationContextPackage(
                segment_id="segment-1",
                part_name="word/document.xml",
                block_id="block-1",
                source_text_with_tokens="Displayed ref text {{FIELD_END_0001}}",
                plain_source_text="Displayed ref text",
                previous_segment_text="Previous line",
                next_segment_text="Next line",
                chapter_section_hint="Chapter 1",
                matched_terminology=[
                    MatchedTerminologyEntry(
                        entry_id="term-1",
                        source_term="Displayed ref text",
                        target_term="Показан референтен текст",
                        matched_text="Displayed ref text",
                        match_start=0,
                        match_end=18,
                    )
                ],
                translation_instructions=["Preserve tokens exactly."],
            )
        ],
    )


def test_prompt_builder_is_deterministic() -> None:
    bundle = _context_bundle()
    provider_config = ProviderConfig(kind=ProviderKind.LLM_JSON, dry_run=True, batch_size=1)
    request = build_translation_request_from_bundle(bundle, provider_config=provider_config)

    prompt_builder = JsonLLMPromptBuilder()
    first = [prompt.model_dump(mode="json") for prompt in prompt_builder.build_batches(request, provider_config=provider_config)]
    second = [prompt.model_dump(mode="json") for prompt in prompt_builder.build_batches(request, provider_config=provider_config)]

    assert first == second
    assert first[0]["segment_ids"] == ["segment-1"]


def test_json_provider_retries_invalid_json_then_succeeds() -> None:
    bundle = _context_bundle()
    provider_config = ProviderConfig(
        kind=ProviderKind.LLM_JSON,
        dry_run=False,
        batch_size=1,
        max_retries=1,
        transport="static_responses",
        options={
            "static_responses": [
                "not json",
                json.dumps(
                    {
                        "items": [
                            {
                                "segment_id": "segment-1",
                                "translation": "Показан референтен текст {{FIELD_END_0001}}",
                                "preserved_tokens": ["{{FIELD_END_0001}}"],
                                "applied_terminology_entry_ids": ["term-1"],
                                "issues": [],
                                "needs_review": False,
                            }
                        ]
                    },
                    ensure_ascii=False,
                ),
            ]
        },
    )
    request = build_translation_request_from_bundle(bundle, provider_config=provider_config)

    execution = build_provider(provider_config).translate(request, provider_config=provider_config)

    assert len(execution.attempts) == 2
    assert execution.attempts[0].success is False
    assert execution.attempts[1].success is True
    assert execution.result.items[0].translation == "Показан референтен текст {{FIELD_END_0001}}"
    assert execution.result.summary is not None
    assert execution.result.summary.retry_count == 1
    assert execution.result.summary.translated_count == 1


def test_json_provider_flags_missing_token_without_retry() -> None:
    bundle = _context_bundle()
    provider_config = ProviderConfig(
        kind=ProviderKind.LLM_JSON,
        dry_run=False,
        batch_size=1,
        max_retries=0,
        transport="static_responses",
        options={
            "static_responses": [
                json.dumps(
                    {
                        "items": [
                            {
                                "segment_id": "segment-1",
                                "translation": "Показан референтен текст",
                                "preserved_tokens": [],
                                "applied_terminology_entry_ids": ["unknown-term"],
                                "issues": [],
                                "needs_review": False,
                            }
                        ]
                    },
                    ensure_ascii=False,
                )
            ]
        },
    )
    request = build_translation_request_from_bundle(bundle, provider_config=provider_config)

    execution = build_provider(provider_config).translate(request, provider_config=provider_config)

    assert len(execution.attempts) == 1
    assert execution.attempts[0].success is True
    result_item = execution.result.items[0]
    assert result_item.needs_review is True
    issue_codes = {issue.code for issue in result_item.issues}
    assert "tokens.translation_mismatch" in issue_codes
    assert "terminology.unknown_entry_id" in issue_codes
