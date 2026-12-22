"""A provider failure names the backend that failed.

Main already classifies a failure for retry (blip_delay, next_step, the model
name in the report) from the HTTP status and the transport exception. What it
could not say is *which* backend failed: a 503 from an OpenAI-compatible
server and a 503 from Gemini both arrived as "the model", and the adapter that
knew its own name had no way to pass it on. That is the whole of this file:
`ProviderError.provider`, set by the shared HTTP path from the adapter's name,
and by the Codex adapter for the failures it raises itself.

The retry rules stay main's: nothing here wraps a transport error, so
blip_delay still sees the httpx exception it classifies on.
"""

import asyncio

import httpx
import pytest

from freefall.providers import _http, anthropic, chatgpt, gemini, openai_compatible, openrouter, vercel
from freefall.providers.base import BLIP_WAIT_S, ProviderError, blip_delay
from freefall.types import Message

KEY = "sk-taxonomy-0123456789abcdef"
BASE = "https://api.example.test"


class Failing(httpx.AsyncBaseTransport):
    def __init__(self, exc: Exception):
        self.exc = exc

    async def handle_async_request(self, request):
        raise self.exc


def answering(status: int, body: bytes = b'{"error": {"message": "nope", "code": "x"}}'):
    def handler(request):
        return httpx.Response(status, content=body, headers={"content-type": "application/json"})

    return httpx.MockTransport(handler)


ADAPTERS = {
    "anthropic": lambda: anthropic.AnthropicProvider("claude-x", KEY, BASE),
    "openai-compatible": lambda: openai_compatible.OpenAICompatibleProvider("m", KEY, BASE),
    "openrouter": lambda: openrouter.OpenRouterProvider("m", KEY, BASE),
    "vercel": lambda: vercel.VercelProvider("v", KEY, BASE),
    "gemini": lambda: gemini.GeminiProvider("gemini-x", KEY, BASE),
}


def stream_error(monkeypatch, make, transport) -> ProviderError:
    """Run one adapter against `transport` and return the ProviderError it raised."""

    async def run():
        client = httpx.AsyncClient(transport=transport)
        monkeypatch.setattr(_http, "client", lambda base_url="": client)
        try:
            provider = make()
            async for _ in provider.stream([Message("user", "hi")]):
                pass
        finally:
            await client.aclose()
        return None

    with pytest.raises(ProviderError) as excinfo:
        asyncio.run(run())
    return excinfo.value


@pytest.mark.parametrize("name", sorted(ADAPTERS))
@pytest.mark.parametrize("status", [401, 429, 503])
def test_a_failed_reply_names_the_provider_that_failed(monkeypatch, name, status):
    error = stream_error(monkeypatch, ADAPTERS[name], answering(status))
    # The adapter's own name, not "the model": the report can say which one.
    assert error.provider == ADAPTERS[name]().name
    assert error.status == status


@pytest.mark.parametrize("name", sorted(ADAPTERS))
def test_the_retry_rules_are_still_mains(monkeypatch, name):
    """Classified from the status, exactly as before: 429 and 5xx are a blip,
    a refused key is not."""
    assert blip_delay(stream_error(monkeypatch, ADAPTERS[name], answering(429))) == BLIP_WAIT_S
    assert blip_delay(stream_error(monkeypatch, ADAPTERS[name], answering(503))) == BLIP_WAIT_S
    assert blip_delay(stream_error(monkeypatch, ADAPTERS[name], answering(401))) is None


@pytest.mark.parametrize("name", sorted(ADAPTERS))
def test_a_transport_failure_stays_the_httpx_error_the_blip_check_reads(monkeypatch, name):
    """Not wrapped: blip_delay classifies a refused connection or a timeout by
    its type, so the shared path hands it on untouched."""

    async def run():
        client = httpx.AsyncClient(transport=Failing(httpx.ConnectError("nodename nor servname provided")))
        monkeypatch.setattr(_http, "client", lambda base_url="": client)
        try:
            provider = ADAPTERS[name]()
            async for _ in provider.stream([Message("user", "hi")]):
                pass
        finally:
            await client.aclose()

    with pytest.raises(httpx.ConnectError) as excinfo:
        asyncio.run(run())
    assert blip_delay(excinfo.value) == BLIP_WAIT_S


# ------------------------------------------------------------------ Codex cases
# The Codex adapter raises its own errors before any HTTP request (a CLI that
# cannot be locked down), so it names itself at the raise, apart from the
# shared HTTP path above.


def _codex_that_cannot_be_locked_down():
    from types import SimpleNamespace

    def run(argv, *args, **kwargs):
        # A CLI that answers nothing useful: no feature it needs can be proven.
        return SimpleNamespace(returncode=1, stdout="", stderr="")

    with pytest.raises(ProviderError) as excinfo:
        chatgpt.launch_argv("/usr/local/bin/codex", run=run)
    return excinfo.value


def test_a_codex_that_cannot_be_locked_down_names_itself():
    error = _codex_that_cannot_be_locked_down()
    assert error.provider == "chatgpt"
    assert "cannot turn off" in str(error)


def test_a_codex_that_cannot_be_locked_down_is_not_a_blip():
    # The CLI cannot be locked down: updating it is the fix, not trying again.
    assert blip_delay(_codex_that_cannot_be_locked_down()) is None


def test_a_codex_mcp_server_still_on_names_itself():
    class Client:
        async def request(self, method, params, timeout=0):
            return {"data": [{"name": "plugin-server", "tools": ["x"]}]}

    with pytest.raises(ProviderError) as excinfo:
        asyncio.run(chatgpt.verify_no_mcp(Client(), {"other-server"}))
    assert excinfo.value.provider == "chatgpt" and "still on" in str(excinfo.value)
