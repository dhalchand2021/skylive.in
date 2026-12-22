"""ByteDance Doubao / Volcengine Ark, OpenAI-compatible Chat Completions.

Endpoint: https://ark.cn-beijing.volces.com/api/v3. Key: `ARK_API_KEY`.
Model ids are either a Doubao model name or an Ark endpoint id (`ep-...`)."""

from __future__ import annotations

from typing import Sequence

from .base import Frame, Message, ProviderError
from .openai_compatible import OpenAICompatibleProvider

BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"
KEY_ENV = "ARK_API_KEY"


class DoubaoProvider(OpenAICompatibleProvider):
    vendor = "doubao"

    def headers(self) -> dict[str, str]:
        if not self._key:
            raise ProviderError(f"no Ark API key (set {KEY_ENV})")
        return super().headers()

    def payload(self, messages: list[Message], images: Sequence[Frame], max_tokens: int) -> dict:
        p = super().payload(messages, images, max_tokens)
        # Doubao Seed 1.6+ models think by default. Older models and endpoint
        # ids leave the parameter out so the server picks its own default.
        name = self.model.lower().rsplit("/", 1)[-1]
        if name.startswith(("doubao-seed-1-6", "doubao-seed-1-8", "doubao-seed-2", "doubao-seed-evolving")):
            p["thinking"] = {"type": "disabled"}
        return p


def create(model: str, config) -> DoubaoProvider:
    return DoubaoProvider(model, config.api_key("doubao"), config.base_url("doubao") or BASE_URL)
