"""OpenCode Console inference provider (OpenAI Chat Completions).

One OpenCode API key (`oc_sk_...`, from Console > Account > Personal API keys
or a service account) reaches three endpoints, chosen by the provider spec:

- `opencode:<model>`: OpenCode Models, pay-as-you-go from workspace credits,
  at https://opencode.ai/inference/openai/v1
- `opencode-go:<model>`: OpenCode Go, Go Plus and Go Teams, at
  https://opencode.ai/inference/go/openai/v1
- `opencode-provider:<model>`: a provider connection added in Console >
  Providers, at https://opencode.ai/inference/custom/<connection_id> (set
  FREEFALL_OPENCODE_PROVIDER_BASE_URL or `[base_urls] opencode-provider`)

All three speak OpenAI Chat Completions at `<base>/chat/completions`. Console
translates any paid or Go text model to that API; free-tier models are only
available from inside OpenCode itself (other clients receive HTTP 403). Go
asks clients to send a stable `x-opencode-session` header for routing and
prompt caching; Freefall sends one per provider instance.
"""

from __future__ import annotations

import uuid

from .base import ProviderError
from .openai_compatible import OpenAICompatibleProvider

BASE_URLS = {
    "opencode": "https://opencode.ai/inference/openai/v1",
    "opencode-go": "https://opencode.ai/inference/go/openai/v1",
}


class OpenCodeProvider(OpenAICompatibleProvider):
    vendor = "opencode"

    def __init__(self, model: str, api_key: str | None, base_url: str, vendor: str = "opencode"):
        super().__init__(model, api_key, base_url, vendor=vendor)
        # Stable for this conversation/provider instance: Go uses it to route
        # a conversation consistently and reuse its prompt cache.
        self.session_id = f"ses_{uuid.uuid4().hex}"

    def headers(self) -> dict[str, str]:
        if not self._key:
            raise ProviderError("no OpenCode API key (set OPENCODE_API_KEY)")
        h = super().headers()
        h["x-opencode-session"] = self.session_id
        return h


def create(model: str, config, vendor: str = "opencode") -> OpenCodeProvider:
    base_url = config.base_url(vendor)
    if not base_url:
        env = f"FREEFALL_{vendor.upper().replace('-', '_')}_BASE_URL"
        raise ProviderError(
            f"no base URL for {vendor}: set {env} or `[base_urls] {vendor} = "
            '"https://opencode.ai/inference/custom/<connection_id>"` in ~/.config/freefall/config.toml'
        )
    return OpenCodeProvider(model, config.api_key("opencode"), base_url, vendor=vendor)
