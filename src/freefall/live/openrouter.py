"""OpenRouter realtime backend for the always-on session.

OpenRouter exposes one realtime WebSocket endpoint
(`wss://openrouter.ai/api/alpha/realtime`) that proxies several providers'
duplex voice models (Gemini Live, Azure Voice Live, Qwen Omni and others)
behind an OpenAI-Realtime-shaped event schema, authenticated with the same
key as the text `openrouter:<model id>` provider
(https://openrouter.ai/docs/guides/overview/multimodal/realtime). That means
a Freefall user with only an OPENROUTER_API_KEY, and no direct Gemini or
OpenAI key, can still use Live mode: `live_provider = "openrouter:<model id>"`
(for example `openrouter:google/gemini-live-1`).

EXPERIMENTAL and UNTESTED against the live API: this endpoint is alpha,
access may be gated per account, and we have not confirmed every event the
proxy sends matches `live/openai.py` exactly. The app never offers it; only
the CLI can select it with `live_provider = "openrouter:..."`. If the model
never calls tools or drops audio, use Gemini Live or OpenAI Realtime
directly. See the Live mode section of the README.

Two differences from plain OpenAI Realtime, handled here:

- the realtime path sits under `/api/alpha`, not `/api/v1`, on the same
  OpenRouter host and key (`base_urls.openrouter-realtime` to override);
- input-audio transcription is left off by default: the alpha endpoint has
  been seen to reject a session with a non-null `transcription` setting, so
  `transcribe=None` here until that is confirmed fixed (pass `transcribe=`
  explicitly to opt back in).

A rejected handshake (no alpha access yet, or an unserved model) is raised
as a `ProviderError` that says so plainly instead of a bare "HTTP 403" or a
silent fallback to another provider: `fallbacks()` in `live/__init__.py` has
no entry for `openrouter:*`, so a failed connection surfaces to the user
rather than quietly retrying on a different company's model.
"""

from __future__ import annotations

from websockets.exceptions import InvalidStatus

from ..providers.base import ProviderError
from .openai import OpenAIRealtimeBackend

DEFAULT_MODEL = "google/gemini-live-1"
DEFAULT_BASE_URL = "https://openrouter.ai/api/alpha"
DOCS_URL = "https://openrouter.ai/docs/guides/overview/multimodal/realtime"


class OpenRouterRealtimeBackend(OpenAIRealtimeBackend):
    vendor = "openrouter"

    def url(self) -> str:
        from urllib.parse import urlencode

        return self.base_url.replace("https://", "wss://", 1) + "/realtime?" + urlencode({"model": self.model})

    async def connect(self, system, tools) -> None:
        try:
            await super().connect(system, tools)
        except InvalidStatus as exc:
            status = exc.response.status_code
            if status in (401, 403):
                raise ProviderError(
                    f"OpenRouter refused the realtime connection (HTTP {status}): its realtime "
                    "API is alpha and may not be enabled for your account yet. Request access "
                    f"and check your model id at {DOCS_URL}, or use gemini-live:<model> / "
                    "openai-realtime:<model> instead if you hold a direct key."
                ) from exc
            if status == 404:
                raise ProviderError(
                    f"OpenRouter has no realtime model {self.model!r} (HTTP 404); check the "
                    f"model id (for example {DEFAULT_MODEL}) at {DOCS_URL}."
                ) from exc
            raise ProviderError(
                f"OpenRouter realtime connection failed (HTTP {status}); its realtime API is "
                f"alpha and may refuse this session. See {DOCS_URL}."
            ) from exc


def create(model: str, config, **kw) -> OpenRouterRealtimeBackend:
    kw.setdefault("transcribe", None)
    return OpenRouterRealtimeBackend(
        model or DEFAULT_MODEL,
        api_key=config.api_key("openrouter"),
        base_url=config.base_url("openrouter-realtime") or DEFAULT_BASE_URL,
        **kw,
    )
