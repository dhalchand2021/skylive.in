"""Zhipu GLM Coding Plan (OpenAI-compatible Chat Completions).

Coding Plan keys are separate from standard API keys and use the coding
endpoint: https://open.bigmodel.cn/api/coding/paas/v4. The lowest tier (Lite)
includes glm-5.3-flash, the plan's vision-language model; glm-5.3-flash only
supports thinking enabled, so the adapter leaves `thinking` unset."""

from __future__ import annotations

from typing import Sequence

from .base import Frame, Message
from .zhipu import ZhipuProvider

BASE_URL = "https://open.bigmodel.cn/api/coding/paas/v4"
KEY_ENV = "ZHIPU_CODING_API_KEY"


class ZhipuCodingProvider(ZhipuProvider):
    vendor = "zhipu-coding"
    key_env = KEY_ENV

    def payload(self, messages: list[Message], images: Sequence[Frame], max_tokens: int) -> dict:
        p = super().payload(messages, images, max_tokens)
        name = self.model.lower().rsplit("/", 1)[-1]
        if name.startswith("glm-5.3-flash"):
            # GLM-5.3-Flash always thinks and counts thinking tokens toward
            # max_tokens; keep thinking shallow and leave room for the command
            # line after it, or the reply can come back with no text at all.
            p["temperature"] = 1
            p["top_p"] = 0.95
            p["reasoning_effort"] = "low"
            p["max_tokens"] = max(max_tokens, 8192)
        return p


def create(model: str, config) -> ZhipuCodingProvider:
    return ZhipuCodingProvider(
        model, config.api_key("zhipu-coding"), config.base_url("zhipu-coding") or BASE_URL
    )
