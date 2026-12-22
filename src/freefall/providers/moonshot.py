"""Moonshot AI (Kimi), OpenAI-compatible Chat Completions.

Default endpoint is mainland China (`https://api.moonshot.cn/v1`). Use
`FREEFALL_MOONSHOT_BASE_URL` or `[base_urls] moonshot = ...` for the global
host (`https://api.moonshot.ai/v1`). The key is `MOONSHOT_API_KEY`."""

from __future__ import annotations

from typing import Sequence

from .base import Frame, Message, ProviderError
from .openai_compatible import OpenAICompatibleProvider

BASE_URL = "https://api.moonshot.cn/v1"
KEY_ENV = "MOONSHOT_API_KEY"


class MoonshotProvider(OpenAICompatibleProvider):
    vendor = "moonshot"

    def headers(self) -> dict[str, str]:
        if not self._key:
            raise ProviderError(f"no Moonshot API key (set {KEY_ENV})")
        return super().headers()

    def payload(self, messages: list[Message], images: Sequence[Frame], max_tokens: int) -> dict:
        p = super().payload(messages, images, max_tokens)
        # Kimi K2.x can switch thinking off; K3/K3.1 always think and reject
        # `thinking: disabled`, so the field is sent only for K2.x models.
        name = self.model.lower().rsplit("/", 1)[-1]
        if name.startswith("kimi-k2"):
            p["thinking"] = {"type": "disabled"}
        return p


def create(model: str, config) -> MoonshotProvider:
    return MoonshotProvider(model, config.api_key("moonshot"), config.base_url("moonshot") or BASE_URL)
