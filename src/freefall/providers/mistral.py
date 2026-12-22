"""Mistral Chat Completions (OpenAI format), streamed.

`mistral:mistral-5-nano` is the Mistral 5 reasoning family: the server sets
temperature from reasoning_effort (build_payload omits one) and some stream
chunks arrive as a list of parts; both are handled in openai_compatible.py.
"""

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
