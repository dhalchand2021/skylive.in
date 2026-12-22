"""Connection reuse across spoken requests (_http.KEEPALIVE_S, _http.warm)
and which hosts a session warms (Session._warm_connections)."""

import asyncio
import json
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


async def sse_server(end_reply=True):
    """A local HTTP/1.1 server streaming chunked SSE replies; counts connections.
    end_reply=False sends [DONE] but never the closing chunk."""
    state = {"connections": 0}

    async def handle(reader, writer):
        state["connections"] += 1
        try:
            while True:
                head = (await reader.readuntil(b"\r\n\r\n")).decode()
                length = next(
                    (int(h.split(":")[1]) for h in head.split("\r\n") if h.lower().startswith("content-length:")), 0
                )
                if length:
                    await reader.readexactly(length)
                if "/responses" in head.split("\r\n")[0]:
                    events = [
                        {"type": "response.output_text.delta", "delta": "ok"},
                        {"type": "response.completed", "response": {}},
                    ]
                else:
                    events = [{"choices": [{"delta": {"content": "ok"}}]}]
                writer.write(
                    b"HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\ntransfer-encoding: chunked\r\n\r\n"
                )
                for part in [f"data: {json.dumps(e)}\n\n" for e in events] + ["data: [DONE]\n\n"]:
                    b = part.encode()
                    writer.write(f"{len(b):x}\r\n".encode() + b + b"\r\n")
                await writer.drain()
                if not end_reply:
                    await asyncio.sleep(30)
                writer.write(b"0\r\n\r\n")
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionResetError, asyncio.CancelledError):
            pass

    srv = await asyncio.start_server(handle, "127.0.0.1", 0)
    return srv, f"http://127.0.0.1:{srv.sockets[0].getsockname()[1]}/v1", state


@pytest.mark.parametrize("kind", ["chat", "responses"])
def test_streamed_replies_reuse_one_connection(kind):
    from freefall.providers.openai_compatible import OpenAICompatibleProvider
    from freefall.providers.openai_responses import OpenAIResponses
    from freefall.types import Message

    async def go():
        srv, base, state = await sse_server()
        p = (
            OpenAIResponses("m", api_key="k", base_url=base)
            if kind == "responses"
            else OpenAICompatibleProvider("m", "k", base)
        )
        try:
            for _ in range(3):
                assert "".join([t async for t in p.stream([Message(role="user", content="hi")])]) == "ok"
        finally:
            await _http.aclose_all()
            srv.close()
        return state["connections"]

    # A reply left unread past its last event made httpx close the connection: three calls, three connections.
    assert asyncio.run(go()) == 1


def test_a_reply_that_never_ends_after_done_does_not_hold_the_call():
    from freefall.providers.openai_compatible import OpenAICompatibleProvider
    from freefall.types import Message

    async def go():
        srv, base, _ = await sse_server(end_reply=False)
        p = OpenAICompatibleProvider("m", "k", base)
        t = asyncio.get_running_loop().time()
        try:
            text = "".join([t async for t in p.stream([Message(role="user", content="hi")])])
        finally:
            await _http.aclose_all()
            srv.close()
        return text, asyncio.get_running_loop().time() - t

    text, took = asyncio.run(go())
    assert text == "ok" and took < 2
