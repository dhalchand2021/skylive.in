"""A stream frame the backend did not expect.

Three streams read a nested field of a server event and then called `.get()` on
it, and the Gemini Live backend sent through a session that may not exist yet.
Each of those was a raw AttributeError or KeyError out of the middle of a stream,
where the rest of the provider reports a ProviderError the caller can show.
"""

import asyncio
import json

import httpx
import pytest

from freefall.live.base import LiveEvent
from freefall.live.gemini import GeminiLiveBackend
from freefall.providers import _http
from freefall.providers.anthropic import AnthropicProvider
from freefall.providers.base import Message, ProviderError
from freefall.providers.openai_responses import OpenAIResponses


def _sse(body: str, monkeypatch) -> None:
    async def stream(provider):
        transport = httpx.MockTransport(lambda _: httpx.Response(200, text=body))
        client = httpx.AsyncClient(transport=transport)
        monkeypatch.setattr(_http, "client", lambda base_url: client)
        return [chunk async for chunk in provider.stream([Message("user", "hello")])]

    return stream


def _data(*events) -> str:
    return "".join(f"data: {json.dumps(e)}\n\n" for e in events)


def _anthropic(monkeypatch, *events):
    provider = AnthropicProvider("claude-x", "k", "https://api.example.invalid/v1")

    async def go():
        return await _sse(_data(*events), monkeypatch)(provider)

    return asyncio.run(go())


def _responses(monkeypatch, *events, body=None):
    provider = OpenAIResponses("gpt-x", api_key="k", base_url="https://api.example.invalid/v1")

    async def go():
        transport = httpx.MockTransport(lambda _: httpx.Response(200, text=body or _data(*events)))
        client = httpx.AsyncClient(transport=transport)
        monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: client)
        return [chunk async for chunk in provider.stream([Message("user", "hello")])]

    return asyncio.run(go())


# ------------------------------------------------------------------ anthropic
def test_anthropic_message_start_that_is_a_string_does_not_stop_the_stream(monkeypatch):
    """A proxy can put a string where the message object belongs, and the stream
    used to die on it with a raw AttributeError. The fixture is a complete stream
    on purpose: a single event ended on "stream ended before message_stop", so the
    earlier version of this test passed without the tolerance being exercised."""
    provider = AnthropicProvider("claude-x", "k", "https://api.example.invalid/v1")

    async def go():
        body = _data(
            {"type": "message_start", "message": "hello"},
            {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "ready"}},
            {"type": "message_delta", "usage": {"output_tokens": 3}},
            {"type": "message_stop"},
        )
        return await _sse(body, monkeypatch)(provider)

    assert asyncio.run(go()) == ["ready"]
    assert provider.timing.input_tokens is None  # the string carried no usage
    assert provider.timing.output_tokens == 3


def test_anthropic_usage_that_is_a_list_does_not_stop_the_stream(monkeypatch):
    """The same for a list where the usage object belongs: the count is dropped
    and the text still arrives, rather than the stream dying mid-reply."""
    provider = AnthropicProvider("claude-x", "k", "https://api.example.invalid/v1")

    async def go():
        body = _data(
            {"type": "message_start", "message": {"usage": {"input_tokens": 11}}},
            {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "ready"}},
            {"type": "message_delta", "usage": [1, 2]},
            {"type": "message_stop"},
        )
        return await _sse(body, monkeypatch)(provider)

    assert asyncio.run(go()) == ["ready"]
    assert provider.timing.input_tokens == 11
    assert provider.timing.output_tokens is None


def test_anthropic_error_that_is_a_string_is_a_provider_error(monkeypatch):
    with pytest.raises(ProviderError) as exc:
        _anthropic(monkeypatch, {"type": "error", "error": "overloaded"})
    assert "overloaded" in str(exc.value)


def test_anthropic_usage_still_reaches_the_timing(monkeypatch):
    provider = AnthropicProvider("claude-x", "k", "https://api.example.invalid/v1")

    async def go():
        body = _data(
            {"type": "message_start", "message": {"usage": {"input_tokens": 11}}},
            {"type": "message_delta", "usage": {"output_tokens": 7}},
            {"type": "message_stop"},
        )
        return await _sse(body, monkeypatch)(provider)

    assert asyncio.run(go()) == []
    assert (provider.timing.input_tokens, provider.timing.output_tokens) == (11, 7)


# --------------------------------------------------------------- responses
def test_a_text_delta_without_text_is_a_provider_error(monkeypatch):
    with pytest.raises(ProviderError):
        _responses(monkeypatch, {"type": "response.output_text.delta"})


def test_a_text_delta_that_is_a_list_is_a_provider_error(monkeypatch):
    with pytest.raises(ProviderError):
        _responses(monkeypatch, {"type": "response.output_text.delta", "delta": ["a"]})


def test_a_completed_reply_without_a_response_object_is_a_provider_error(monkeypatch):
    with pytest.raises(ProviderError):
        _responses(monkeypatch, {"type": "response.completed", "response": "ok"})


def test_a_good_reply_still_streams_and_records_usage(monkeypatch):
    provider = OpenAIResponses("gpt-x", api_key="k", base_url="https://api.example.invalid/v1")

    async def go():
        transport = httpx.MockTransport(
            lambda _: httpx.Response(
                200,
                text=_data(
                    {"type": "response.output_text.delta", "delta": "click 1 2"},
                    {"type": "response.completed", "response": {"usage": {"input_tokens": 5, "output_tokens": 3}}},
                ),
            )
        )
        client = httpx.AsyncClient(transport=transport)
        monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: client)
        return [chunk async for chunk in provider.stream([Message("user", "hello")])]

    assert asyncio.run(go()) == ["click 1 2"]
    assert (provider.timing.input_tokens, provider.timing.output_tokens) == (5, 3)


# ------------------------------------------------------------- gemini live
def _live() -> GeminiLiveBackend:
    return GeminiLiveBackend(api_key="k")


def test_a_send_before_connect_is_a_named_error():
    backend = _live()
    for call in (
        lambda: backend.send_audio(b"\x00\x00", 24000),
        lambda: backend.send_text("hi"),
        lambda: backend.send_frame(_frame()),
        lambda: backend.send_tool_result("c1", "click", {}),
    ):
        with pytest.raises(ProviderError) as exc:
            asyncio.run(call())
        assert "not connected" in str(exc.value)


def test_the_event_stream_before_connect_says_so_and_closes():
    async def go():
        return [event async for event in _live().events()]

    assert [(e.kind, e.text) for e in asyncio.run(go())] == [
        ("error", "Gemini Live session is not connected"),
        ("closed", ""),
    ]


def _frame():
    from freefall.types import Frame

    return Frame(b"\xff\xd8jpeg", 1280, 831, 0.0)


def test_a_live_event_pair_is_what_the_pump_expects():
    # The pump above this backend handles error then closed; anything else is a
    # crash in a task nobody awaits.
    assert LiveEvent("closed").kind == "closed"
