"""MiniMax, OpenAI-compatible Chat Completions.

Default endpoint is mainland China: https://api.minimaxi.com/v1 (global:
https://api.minimax.io/v1, via `FREEFALL_MINIMAX_BASE_URL`). Key:
`MINIMAX_API_KEY`."""

from __future__ import annotations

from typing import Sequence

from .base import Frame, Message, ProviderError
from .openai_compatible import OpenAICompatibleProvider

BASE_URL = "https://api.minimaxi.com/v1"
KEY_ENV = "MINIMAX_API_KEY"


class MiniMaxProvider(OpenAICompatibleProvider):
    vendor = "minimax"
    key_env = KEY_ENV

    def headers(self) -> dict[str, str]:
        if not self._key:
            raise ProviderError(f"no MiniMax API key (set {self.key_env})")
        return super().headers()

    def payload(self, messages: list[Message], images: Sequence[Frame], max_tokens: int) -> dict:
        p = super().payload(messages, images, max_tokens)
        # MiniMax models need temperature 1 and top_p 0.95.
        p["temperature"] = 1
        p["top_p"] = 0.95
        name = self.model.lower().rsplit("/", 1)[-1]
        if name == "minimax-m3":
            # Only M3 can switch thinking off; M3.1-Flash and M4 require it.
            p["thinking"] = {"type": "disabled"}
        elif name.startswith(("minimax-m3.1", "minimax-m4")):
            # Keep adaptive thinking light and leave room for both the
            # reasoning tokens and the command line.
            p["reasoning_effort"] = "low"
            p["max_tokens"] = max(max_tokens, 2048)
        return p


def create(model: str, config) -> MiniMaxProvider:
    return MiniMaxProvider(model, config.api_key("minimax"), config.base_url("minimax") or BASE_URL)
