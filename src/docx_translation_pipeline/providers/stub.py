from __future__ import annotations

from ..exceptions import StageNotImplementedError
from ..models import ProviderConfig, TranslationProviderOutput, TranslationRequest
from .base import TranslationProvider


class StubTranslationProvider(TranslationProvider):
    """Explicit no-op provider used while the translation stage is unimplemented."""

    def translate(
        self,
        request: TranslationRequest,
        *,
        provider_config: ProviderConfig,
    ) -> TranslationProviderOutput:
        raise StageNotImplementedError(
            "Translation provider execution is not implemented yet. "
            "The skeleton only defines the provider abstraction."
        )
