from __future__ import annotations

from abc import ABC, abstractmethod

from ..models import ProviderConfig, TranslationProviderOutput, TranslationRequest


class TranslationProvider(ABC):
    """Provider interface for future translation backends."""

    @abstractmethod
    def translate(
        self,
        request: TranslationRequest,
        *,
        provider_config: ProviderConfig,
    ) -> TranslationProviderOutput:
        raise NotImplementedError
