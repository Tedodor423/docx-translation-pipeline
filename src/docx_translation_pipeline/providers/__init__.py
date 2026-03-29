from __future__ import annotations

from ..core.enums import ProviderKind
from ..models import ProviderConfig, TranslationContextBundle, TranslationRequest
from .base import TranslationProvider
from .json_llm import JsonLLMTranslationProvider
from .prompting import JsonLLMPromptBuilder, RESPONSE_SCHEMA, SYSTEM_PROMPT_TEMPLATE, USER_PROMPT_TEMPLATE
from .requests import build_translation_request
from .stub import StubTranslationProvider
from .tokens import extract_placeholder_tokens
from .transport import build_transport


def build_provider(config: ProviderConfig) -> TranslationProvider:
    if config.kind == ProviderKind.STUB:
        return StubTranslationProvider()
    if config.kind == ProviderKind.LLM_JSON:
        return JsonLLMTranslationProvider(transport=build_transport(config))
    raise ValueError(f"Unsupported provider kind: {config.kind}")


def build_translation_request_from_bundle(
    bundle: TranslationContextBundle,
    *,
    provider_config: ProviderConfig,
) -> TranslationRequest:
    return build_translation_request(bundle, provider_config=provider_config)


__all__ = [
    "JsonLLMPromptBuilder",
    "JsonLLMTranslationProvider",
    "RESPONSE_SCHEMA",
    "SYSTEM_PROMPT_TEMPLATE",
    "StubTranslationProvider",
    "TranslationProvider",
    "USER_PROMPT_TEMPLATE",
    "build_provider",
    "build_translation_request_from_bundle",
    "build_transport",
    "build_translation_request",
    "extract_placeholder_tokens",
]
