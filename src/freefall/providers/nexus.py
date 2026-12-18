"""Nexus (Fireworks Nexus plan): the Nexus Auto router on the Fireworks API.

Spec `nexus[:<model>]`, default `auto` (Nexus Auto, which picks an open model
per turn from the ones the Nexus plan includes). The key comes from
NEXUS_API_KEY, FIREWORKS_API_KEY, or the macOS Keychain item the Nexus CLI
stores at `nexus login`.
"""

from __future__ import annotations

from .base import ProviderError
from .openai_compatible import OpenAICompatibleProvider

BASE_URL = "https://api.fireworks.ai/inference/v1"
DEFAULT_MODEL = "auto"


class NexusProvider(OpenAICompatibleProvider):
    vendor = "nexus"

    def headers(self) -> dict[str, str]:
        if not self._key:
            raise ProviderError("no Nexus API key (set NEXUS_API_KEY or FIREWORKS_API_KEY, or run: nexus login)")
        return super().headers()


def create(model: str, config) -> NexusProvider:
    return NexusProvider(
        model or DEFAULT_MODEL,
        config.api_key("nexus"),
        config.base_url("nexus") or BASE_URL,
        reasoning_effort=config.reasoning_effort,
    )
