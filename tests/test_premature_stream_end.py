"""A stream the server cuts off early must not pass for a complete reply.

The command parser runs the last line a reply ends with, and `sse_json`
returns normally when a connection closes mid-reply (no [DONE], no
finish_reason), so a half-written `click 640 3` would run as if the model
meant it. Each chat adapter therefore checks that the server actually
finished its reply - the same guard the Anthropic adapter already has
("stream ended before message_stop").
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from freefall.config import Config
from freefall.providers import _http, get_provider
from freefall.providers.base import Message, ProviderError


def cfg_with(monkeypatch, **env):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    return Config()


@pytest.fixture
def mock(monkeypatch):
    def install(handler):
        c = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        monkeypatch.setattr(_http, "client", lambda base_url="": c)

    return install


def sse(*events, done=True):
    body = "".join(f"data: {json.dumps(e)}\n\n" for e in events)
    if done:
        body += "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})


def collect(provider):
    async def go():
        return "".join([c async for c in provider.stream([Message("user", "click Apply")], images=(), max_tokens=50)])

    return asyncio.run(go())


CUT_REPLY = {"choices": [{"delta": {"content": "click 1 2\nclick 6"}}]}
GEMINI_CUT_REPLY = {"candidates": [{"content": {"parts": [{"text": "click 1 2\nclick 6"}]}}]}
COMPAT_ENV = {
    "OPENAI_API_KEY": "",
    "OPENAI_COMPATIBLE_API_KEY": "k",
    "FREEFALL_OPENAI_COMPATIBLE_BASE_URL": "http://127.0.0.1:9/v1",
}


def test_openai_stream_cut_without_finish_reason_raises(mock, monkeypatch):
    mock(lambda r: sse(CUT_REPLY, done=False))
    p = get_provider("openai-compatible:gpt-6.1", cfg_with(monkeypatch, **COMPAT_ENV))
    with pytest.raises(ProviderError, match="finish_reason"):
        collect(p)


def test_openai_stream_with_done_but_no_finish_reason_still_completes(mock, monkeypatch):
    # Some compatible servers never send finish_reason; [DONE] alone says done.
    mock(lambda r: sse(CUT_REPLY, done=True))
    p = get_provider("openai-compatible:gpt-6.1", cfg_with(monkeypatch, **COMPAT_ENV))
    assert collect(p) == "click 1 2\nclick 6"


def test_openai_stream_with_finish_reason_completes(mock, monkeypatch):
    mock(lambda r: sse(CUT_REPLY, {"choices": [{"delta": {}, "finish_reason": "stop"}]}))
    p = get_provider("openai-compatible:gpt-6.1", cfg_with(monkeypatch, **COMPAT_ENV))
    assert collect(p) == "click 1 2\nclick 6"


@pytest.mark.parametrize("placeholder", ["", False])
def test_openai_placeholder_finish_reason_raises(mock, monkeypatch, placeholder):
    # An empty string or JSON false is not a finish reason; a stream that then
    # ends without [DONE] is still cut off, so its last half line must not run.
    mock(lambda r: sse(CUT_REPLY, {"choices": [{"delta": {}, "finish_reason": placeholder}]}, done=False))
    p = get_provider("openai-compatible:gpt-6.1", cfg_with(monkeypatch, **COMPAT_ENV))
    with pytest.raises(ProviderError, match="finish_reason"):
        collect(p)


def test_vercel_placeholder_finish_reason_raises(mock, monkeypatch):
    mock(lambda r: sse(CUT_REPLY, {"choices": [{"delta": {}, "finish_reason": ""}]}, done=False))
    p = get_provider("vercel:google/gemini-3.1-flash-lite", cfg_with(monkeypatch, AI_GATEWAY_API_KEY="k"))
    with pytest.raises(ProviderError, match="finish_reason"):
        collect(p)


def test_vercel_stream_cut_without_finish_reason_raises(mock, monkeypatch):
    mock(lambda r: sse(CUT_REPLY, done=False))
    p = get_provider("vercel:google/gemini-3.1-flash-lite", cfg_with(monkeypatch, AI_GATEWAY_API_KEY="k"))
    with pytest.raises(ProviderError, match="finish_reason"):
        collect(p)


def test_vercel_stream_with_finish_reason_completes(mock, monkeypatch):
    mock(lambda r: sse(CUT_REPLY, {"choices": [{"delta": {}, "finish_reason": "stop"}]}))
    p = get_provider("vercel:google/gemini-3.1-flash-lite", cfg_with(monkeypatch, AI_GATEWAY_API_KEY="k"))
    assert collect(p) == "click 1 2\nclick 6"


def test_gemini_stream_cut_without_finish_reason_raises(mock, monkeypatch):
    mock(lambda r: sse(GEMINI_CUT_REPLY, done=False))
    p = get_provider("gemini:gemini-3.1-flash-lite", cfg_with(monkeypatch, GEMINI_API_KEY="g"))
    with pytest.raises(ProviderError, match="finishReason"):
        collect(p)


def test_gemini_stream_with_finish_reason_completes(mock, monkeypatch):
    event = {"candidates": [{"content": {"parts": [{"text": "click 1 2\nclick 6"}]}, "finishReason": "STOP"}]}
    mock(lambda r: sse(event))
    p = get_provider("gemini:gemini-3.1-flash-lite", cfg_with(monkeypatch, GEMINI_API_KEY="g"))
    assert collect(p) == "click 1 2\nclick 6"


@pytest.mark.parametrize("placeholder", ["", False])
def test_gemini_placeholder_finish_reason_raises(mock, monkeypatch, placeholder):
    event = {"candidates": [{"content": {"parts": [{"text": "click 1 2\nclick 6"}]}, "finishReason": placeholder}]}
    mock(lambda r: sse(event, done=False))
    p = get_provider("gemini:gemini-3.1-flash-lite", cfg_with(monkeypatch, GEMINI_API_KEY="g"))
    with pytest.raises(ProviderError, match="finishReason"):
        collect(p)


def test_gemini_computer_use_stream_cut_without_finish_reason_raises(mock, monkeypatch):
    mock(lambda r: sse(GEMINI_CUT_REPLY, done=False))
    p = get_provider("gemini-computer-use:gemini-4-neon", cfg_with(monkeypatch, GEMINI_API_KEY="g"))
    with pytest.raises(ProviderError, match="finishReason"):
        collect(p)


def test_gemini_computer_use_stream_with_finish_reason_completes(mock, monkeypatch):
    event = {"candidates": [{"content": {"parts": [{"text": "click 1 2\nclick 6"}]}, "finishReason": "STOP"}]}
    mock(lambda r: sse(event))
    p = get_provider("gemini-computer-use:gemini-4-neon", cfg_with(monkeypatch, GEMINI_API_KEY="g"))
    # Plain text parts become one say line in the computer-use adapter.
    assert collect(p) == 'say "click 1 2 click 6"\n'
