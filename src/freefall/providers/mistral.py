"""Mistral La Plateforme Chat Completions (OpenAI format), streamed.

One key (MISTRAL_API_KEY) for every Mistral model, e.g.
`mistral:mistral-small-latest` (fast, reads images) or
`mistral:mistral-medium-latest`. Reasoning models stream their thinking as
content parts; the shared client keeps only the text parts."""

from __future__ import annotations

from collections.abc import Sequence

from .base import Frame, Message, ProviderError
from .openai_compatible import OpenAICompatibleProvider


class MistralProvider(OpenAICompatibleProvider):
    vendor = "mistral"

    def headers(self) -> dict[str, str]:
        if not self._key:
            raise ProviderError("no Mistral API key (set MISTRAL_API_KEY)")
        return super().headers()

    def payload(self, messages: list[Message], images: Sequence[Frame], max_tokens: int) -> dict:
        p = super().payload(messages, images, max_tokens)
        if self.model.startswith("mistral-5"):
            # HTTP 400: "temperature is controlled by reasoning_effort for this model"
            del p["temperature"]
        return p


def create(model: str, config) -> MistralProvider:
    return MistralProvider(model, config.api_key("mistral"), config.base_url("mistral"))
