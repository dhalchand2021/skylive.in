"""Kilo Code gateway: one key (KILO_API_KEY), many models, and the Auto Kilo
routes (`kilo-auto/efficient`, `kilo-auto/free`, ...).

Spec `kilo:<model>`, e.g. `kilo:kilo-auto/efficient`. The gateway speaks
OpenAI Chat Completions at https://api.kilo.ai/api/gateway, so frames travel
as `image_url` parts and the reply streams back in `delta.content`.

The Auto Kilo models pick a model per request: `kilo-auto/efficient` is the
cheapest one that gets the job done, and takes images (1M context). Some
models it routes to think first: those chunks come as `delta.reasoning`, which
is not a command line and is dropped; only `delta.content` is yielded. The
gateway takes no `reasoning_effort`, so none is sent.

`freefall models --provider kilo --vision --tools` lists the models only through
the public catalog (src/freefall/catalog.py); the gateway also lists them at
`<base>/models` without a key.
"""

from __future__ import annotations

from .base import ProviderError
from .openai_compatible import OpenAICompatibleProvider

BASE_URL = "https://api.kilo.ai/api/gateway"
KEY_ENVS = ("KILO_API_KEY", "KILOCODE_API_KEY")


class KiloProvider(OpenAICompatibleProvider):
    vendor = "kilo"

    def headers(self) -> dict[str, str]:
        if not self._key:
            raise ProviderError(f"no Kilo Code API key (set {KEY_ENVS[0]})")
        return super().headers()


def create(model: str, config) -> KiloProvider:
    return KiloProvider(model, config.api_key("kilo"), config.base_url("kilo") or BASE_URL)
