"""OpenCode Go (opencode.ai): OpenAI-compatible Chat Completions through the
OpenCode Go gateway. The gateway routes a conversation by its
`x-opencode-session` header and rejects requests without one, so each provider
instance keeps one stable session id for its lifetime."""

from __future__ import annotations

import uuid

from ..config import Config
from .base import ProviderError
from .openai_compatible import OpenAICompatibleProvider


class OpenCodeGoProvider(OpenAICompatibleProvider):
    vendor = "opencode-go"

    def __init__(
        self,
        model: str,
        api_key: str | None,
        base_url: str,
        *,
        reasoning_effort: str = "",
    ) -> None:
        super().__init__(
            model,
            api_key,
            base_url,
            vendor=self.vendor,
            reasoning_effort=reasoning_effort,
        )
        self.session_id = uuid.uuid4().hex

    def headers(self) -> dict[str, str]:
        if not self._key:
            raise ProviderError("no OpenCode Go API key (set OPENCODE_API_KEY)")
        headers = super().headers()
        headers["x-opencode-session"] = self.session_id
        return headers


def create(model: str, config: Config, vendor: str = "opencode-go") -> OpenCodeGoProvider:
    key_vendor = vendor if vendor in config.key_envs else "openai-compatible"
    return OpenCodeGoProvider(
        model,
        config.api_key(key_vendor),
        config.base_url(vendor),
        reasoning_effort=config.reasoning_effort,
    )
