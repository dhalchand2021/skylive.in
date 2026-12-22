"""OpenDesign Go: one key for 100+ text, vision, and multimodal models over an
OpenAI-compatible endpoint, e.g. opendesign:gpt-6-luna or opendesign:claude-haiku-5-5."""

from __future__ import annotations

from .base import ProviderError
from .openai_compatible import OpenAICompatibleProvider

DEFAULT_BASE_URL = "https://amr-link.open-design.ai/v1"


class OpenDesignProvider(OpenAICompatibleProvider):
    vendor = "opendesign"

    def headers(self) -> dict[str, str]:
        if not self._key:
            raise ProviderError("no OpenDesign Go API key (set OPENDESIGN_API_KEY)")
        h = super().headers()
        h["x-title"] = "Freefall"
        return h


async def list_models(base_url: str = DEFAULT_BASE_URL) -> list[dict]:
    """Model list from OpenDesign Go."""
    from ._http import client

    resp = await client(base_url).get(f"{base_url}/models")
    resp.raise_for_status()
    return resp.json().get("data", [])


def create(model: str, config) -> OpenDesignProvider:
    return OpenDesignProvider(model, config.api_key("opendesign"), config.base_url("opendesign"))
