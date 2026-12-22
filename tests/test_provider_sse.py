import asyncio

import httpx
import pytest

from freefall.providers import _http
from freefall.providers.base import Message, ProviderError
from freefall.providers.openai_compatible import OpenAICompatibleProvider


def collect(monkeypatch, body: str) -> list[str]:
    async def stream():
        transport = httpx.MockTransport(lambda _: httpx.Response(200, text=body))
        async with httpx.AsyncClient(transport=transport) as client:
            monkeypatch.setattr(_http, "client", lambda base_url: client)
            provider = OpenAICompatibleProvider("test", None, "https://example.invalid")
            return [s async for s in provider.stream([Message("user", "hello")])]

    return asyncio.run(stream())


def test_comments_alone_are_not_stream_data(monkeypatch):
    with pytest.raises(ProviderError, match="sent no stream events"):
        collect(monkeypatch, ": keepalive\n\n")


def test_stream_can_finish_without_text(monkeypatch):
    assert collect(monkeypatch, "data: [DONE]\n\n") == []
    assert collect(monkeypatch, ': keepalive\n\ndata: {"usage": {"prompt_tokens": 7}}\n\ndata: [DONE]\n\n') == []


def test_multiline_event_keeps_nested_data_and_ignores_comments(monkeypatch):
    body = (
        "event: message\r\n"
        'data: {"choices": [\r\n'
        ": keepalive\r\n"
        'data: {"delta": {"content": "hello"}}\r\n'
        "data:]}\r\n\r\n"
        "data: [DONE]\r\n\r\n"
        'data: {"choices": [{"delta": {"content": "ignored"}}]}\r\n\r\n'
    )
    assert collect(monkeypatch, body) == ["hello"]


def test_sse_data_keeps_the_last_event_at_eof_without_a_terminator():
    body = 'data: {"choices":\n\ndata: {"choices":\ndata: [{"delta": {"content": "last"}}]}'
    resp = httpx.Response(200, text=body)

    async def run():
        return [data async for data in _http._sse_data(resp)]

    out = asyncio.run(run())
    assert out[-1] is None  # EOF still marks the final event boundary
    assert [d for d in out if d is not None][-1] == '[{"delta": {"content": "last"}}]}'


def test_a_stream_that_ends_at_eof_without_a_terminator_is_refused(monkeypatch):
    body = 'data: {"choices":\n\ndata: {"choices":\ndata: [{"delta": {"content": "last"}}]}'
    with pytest.raises(ProviderError, match="without finish_reason or \\[DONE\\]"):
        collect(monkeypatch, body)


def test_single_line_events_without_blank_separators(monkeypatch):
    body = (
        'data: {"choices": [{"delta": {"content": "one"}}]}\n'
        'data: {"choices": [{"delta": {"content": "two"}}]}\n'
        "data: [DONE]\n"
    )
    assert collect(monkeypatch, body) == ["one", "two"]


def test_bad_line_does_not_hide_next_complete_object(monkeypatch):
    body = 'data: not-json\ndata: {"choices": [{"delta": {"content": "ok"}}]}\n\ndata: [DONE]\n\n'
    assert collect(monkeypatch, body) == ["ok"]
