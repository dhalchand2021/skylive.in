"""LiteLLM proxy: your own gateway, one virtual key, any model it routes.

Spec `litellm:<model id>`, where the id is the `model_name` the proxy
serves, e.g. `litellm:gpt-6-luna`. The proxy speaks OpenAI Chat Completions,
so frames travel as `image_url` parts. There is no default address: the proxy
runs on a host of yours, so set it in `[base_urls] litellm` in the config file
or in FREEFALL_LITELLM_BASE_URL (for example `https://llm.example.com/v1`). The
virtual key is read from LITELLM_API_KEY and sent as a Bearer token; a proxy
started without a master key needs none.

The proxy can front any model, and some (the gpt-5 family) refuse a
temperature other than their default, so none is sent."""

from __future__ import annotations

from typing import AsyncIterator, Sequence

from .base import Frame, Message, ProviderError, ToolSpec
from .openai_compatible import OpenAICompatibleProvider


class LiteLLMProvider(OpenAICompatibleProvider):
    vendor = "litellm"

    def payload(self, messages: list[Message], images: Sequence[Frame], max_tokens: int) -> dict:
        p = super().payload(messages, images, max_tokens)
        p.pop("temperature", None)
        return p

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        if not self.base_url:
            raise ProviderError("no LiteLLM address (set FREEFALL_LITELLM_BASE_URL or [base_urls] litellm)")
        async for text in super().stream(messages, images=images, tools=tools, max_tokens=max_tokens):
            yield text


def create(model: str, config) -> LiteLLMProvider:
    return LiteLLMProvider(model, config.api_key("litellm"), config.base_url("litellm"))
