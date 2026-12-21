"""Connection reuse across spoken requests (_http.KEEPALIVE_S, _http.warm)
and which hosts a session warms (Session._warm_connections)."""

import asyncio
from types import SimpleNamespace

import httpx
import pytest

from freefall.config import Config
from freefall.providers import _http
from freefall.providers._http import warm as real_warm
from freefall.server.session import Session

URL = "https://openrouter.ai/api/v1"


@pytest.fixture
def heads(monkeypatch):
    """The real warm() over a mock transport; returns the requests it sent."""
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(404)

    c = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(_http, "warm", real_warm)
    monkeypatch.setattr(_http, "client", lambda base_url="": c)
    monkeypatch.setattr(_http, "_used", {})
    return seen


def test_pooled_client_keeps_idle_connections_past_a_pause():
    async def go():
        c = _http.client("https://example.invalid/v1")
        try:
            return c._transport._pool._keepalive_expiry
        finally:
            await _http.aclose_all()

    assert asyncio.run(go()) == _http.KEEPALIVE_S > 5


def test_warm_sends_one_head_with_no_key_or_body(heads):
    asyncio.run(_http.warm(URL))
    assert [(r.method, str(r.url)) for r in heads] == [("HEAD", URL)]
    assert "authorization" not in heads[0].headers and heads[0].content == b""


def test_warm_skips_local_servers_and_empty_urls(heads):
    for url in ("", "http://127.0.0.1:11434/v1", "http://localhost:1234/v1"):
        asyncio.run(_http.warm(url))
    assert heads == []


def test_warm_skips_a_connection_used_recently(heads):
    async def go():
        _http._used[URL] = asyncio.get_running_loop().time()
        await _http.warm(URL)

    asyncio.run(go())
    assert heads == []


def test_warm_leaves_errors_to_the_request(monkeypatch):
    def refuse(request):
        raise httpx.ConnectError("offline", request=request)

    c = httpx.AsyncClient(transport=httpx.MockTransport(refuse))
    monkeypatch.setattr(_http, "client", lambda base_url="": c)
    monkeypatch.setattr(_http, "_used", {})
    asyncio.run(real_warm(URL))  # no exception


def warmed(monkeypatch, **cfg):
    urls = []

    async def record(url):
        urls.append(url)

    monkeypatch.setattr(_http, "warm", record)
    asyncio.run(Session._warm_connections(SimpleNamespace(cfg=Config(**cfg))))
    return sorted(urls)


def test_session_warms_only_services_it_has_a_key_for(monkeypatch):
    for k in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "DEEPSEEK_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    # The default decider is OpenAI's: without an OpenAI key it is never called, so never warmed.
    got = warmed(
        monkeypatch,
        provider="openrouter:anthropic/claude-haiku-5.5",
        decider="openai:gpt-6-luna",
        stt="openai:gpt-4o-mini-transcribe",
    )
    assert got == [URL]


def test_session_warms_a_structured_deciders_provider_and_speech_host(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    got = warmed(
        monkeypatch,
        provider="fake:demo",
        decider="structured:openrouter:google/gemini-3.5-flash-lite",
        stt="openai:gpt-4o-mini-transcribe",
    )
    assert got == ["https://api.openai.com/v1", URL]
