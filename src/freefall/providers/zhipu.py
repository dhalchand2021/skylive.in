"""Zhipu AI (BigModel / GLM), OpenAI-compatible Chat Completions.

Endpoint: https://open.bigmodel.cn/api/paas/v4. Key: `ZHIPUAI_API_KEY`."""

from __future__ import annotations

from typing import Sequence

from .base import Frame, Message, ProviderError
from .openai_compatible import OpenAICompatibleProvider

BASE_URL = "https://open.bigmodel.cn/api/paas/v4"
KEY_ENV = "ZHIPUAI_API_KEY"


class ZhipuProvider(OpenAICompatibleProvider):
    vendor = "zhipu"
    key_env = KEY_ENV

    def headers(self) -> dict[str, str]:
        if not self._key:
            raise ProviderError(f"no Zhipu AI API key (set {self.key_env})")
        return super().headers()

    def payload(self, messages: list[Message], images: Sequence[Frame], max_tokens: int) -> dict:
        p = super().payload(messages, images, max_tokens)
        # GLM-4.5 and later hybrid models think by default. Planning wants the
        # command line first.
        name = self.model.lower().rsplit("/", 1)[-1]
        if name.startswith(("glm-4.5", "glm-4.6", "glm-4.7", "glm-4.8", "glm-4.9", "glm-5")) and not name.startswith(
            "glm-5.3-flash"
        ):
            p["thinking"] = {"type": "disabled"}
        return p


def create(model: str, config) -> ZhipuProvider:
    return ZhipuProvider(model, config.api_key("zhipu"), config.base_url("zhipu") or BASE_URL)
