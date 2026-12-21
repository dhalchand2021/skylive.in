"""Tests for OpenAICompatibleProvider and OpenRouterProvider stream and URL edge cases."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from freefall.providers import _http
from freefall.providers.base import Message, ProviderError
from freefall.providers.openai_compatible import OpenAICompatibleProvider
from freefall.providers.openrouter import list_models


def _sse(events: list[dict]) -> httpx.Response:
    body = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode("utf-8"), headers={"content-type": "text/event-stream"})


def _install_mock(monkeypatch, handler):
    seen: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(wrapped))
    monkeypatch.setattr(_http, "client", lambda base_url="": client)
    return seen, client


def test_null_error_field_in_sse_chunk_is_ignored(monkeypatch):
    seen, client = _install_mock(
        monkeypatch,
        lambda _r: _sse(
            [
                {"error": None, "choices": [{"delta": {"content": "click 10 20\n"}}]},
            ]
        ),
    )

    async def _run():
        try:
            p = OpenAICompatibleProvider("llama", None, "http://localhost:11434/v1")
            return [c async for c in p.stream([Message("user", "go")])]
        finally:
            await client.aclose()

    assert "".join(asyncio.run(_run())) == "click 10 20\n"
    assert len(seen) == 1


def test_real_error_field_still_raises_provider_error(monkeypatch):
    _, client = _install_mock(
        monkeypatch,
        lambda _r: _sse([{"error": {"message": "rate limit exceeded"}}]),
    )

    async def _run():
        try:
            p = OpenAICompatibleProvider("llama", None, "http://localhost:11434/v1")
            async for _ in p.stream([Message("user", "go")]):
                pass
        finally:
            await client.aclose()

    with pytest.raises(ProviderError, match="rate limit exceeded"):
        asyncio.run(_run())


def test_partial_usage_chunks_do_not_clobber_recorded_token_counts(monkeypatch):
    _, client = _install_mock(
        monkeypatch,
        lambda _r: _sse(
            [
                {"choices": [{"delta": {"content": "wait 5\n"}}], "usage": {"prompt_tokens": 120}},
                {"choices": [], "usage": {"prompt_tokens": None, "completion_tokens": 14}},
            ]
        ),
    )

    async def _run():
        try:
            p = OpenAICompatibleProvider("llama", None, "http://localhost:11434/v1")
            out = [c async for c in p.stream([Message("user", "go")])]
            return p, out
        finally:
            await client.aclose()

    p, out = asyncio.run(_run())
    assert "".join(out) == "wait 5\n"
    assert p.timing.input_tokens == 120
    assert p.timing.output_tokens == 14


def test_trailing_slash_in_base_url_is_normalized(monkeypatch):
    seen, client = _install_mock(
        monkeypatch,
        lambda req: (
            httpx.Response(200, json={"data": [{"id": "m1"}]})
            if req.url.path.endswith("/models")
            else _sse([{"choices": [{"delta": {"content": "ok\n"}}]}])
        ),
    )

    async def _run():
        try:
            p = OpenAICompatibleProvider("llama", None, "http://localhost:11434/v1/")
            _ = [c async for c in p.stream([Message("user", "go")])]
            models = await list_models("https://openrouter.ai/api/v1/")
            return models
        finally:
            await client.aclose()

    models = asyncio.run(_run())
    assert models == [{"id": "m1"}]
    assert seen[0].url.path == "/v1/chat/completions"
    assert seen[1].url.path == "/api/v1/models"
