"""Alibaba Cloud Model Studio (Qwen / DashScope), OpenAI-compatible Chat Completions.

Default endpoint is the mainland China (Beijing) compatible-mode host. Use
`FREEFALL_QWEN_BASE_URL` or `[base_urls] qwen = ...` for the Singapore host
(`https://dashscope-intl.aliyuncs.com/compatible-mode/v1`). The key is
`DASHSCOPE_API_KEY`, the same key the Qwen Omni live backend reads."""

from __future__ import annotations

from typing import Sequence

from .base import Frame, Message, ProviderError
from .openai_compatible import OpenAICompatibleProvider

BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
KEY_ENV = "DASHSCOPE_API_KEY"


class QwenProvider(OpenAICompatibleProvider):
    vendor = "qwen"

    def headers(self) -> dict[str, str]:
        if not self._key:
            raise ProviderError(f"no DashScope API key (set {KEY_ENV})")
        return super().headers()

    def payload(self, messages: list[Message], images: Sequence[Frame], max_tokens: int) -> dict:
        p = super().payload(messages, images, max_tokens)
        # Hybrid Qwen3/Qwen4 models think by default. Thinking delays the first
        # command line and can spend max_tokens before any command is written.
        name = self.model.lower().rsplit("/", 1)[-1]
        if name.startswith(("qwen3", "qwen4")):
            p["enable_thinking"] = False
        return p


def create(model: str, config) -> QwenProvider:
    return QwenProvider(model, config.api_key("dashscope"), config.base_url("qwen") or BASE_URL)
