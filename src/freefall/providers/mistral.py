"""Mistral La Plateforme Chat Completions (OpenAI format), streamed.

One key (MISTRAL_API_KEY) for every Mistral model, e.g.
`mistral:mistral-small-latest` (fast, reads images) or
`mistral:mistral-medium-latest`. Reasoning models stream their thinking as
content parts; the shared client keeps only the text parts."""

from __future__ import annotations

from .base import ProviderError
from .openai_compatible import OpenAICompatibleProvider


class MistralProvider(OpenAICompatibleProvider):
    vendor = "mistral"

    def headers(self) -> dict[str, str]:
        if not self._key:
            raise ProviderError("no Mistral API key (set MISTRAL_API_KEY)")
        return super().headers()


def create(model: str, config) -> MistralProvider:
    return MistralProvider(model, config.api_key("mistral"), config.base_url("mistral"))
