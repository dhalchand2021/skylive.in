"""Unit tests for OpenAIResponses malformed SSE and HTTP error handling."""

import asyncio
import httpx
import pytest

from freefall.providers.base import Message, ProviderError
from freefall.providers.openai_responses import OpenAIResponses


def _stream_with_lines(lines: list[str], *, status_code: int = 200):
    async def collect():
        transport = httpx.MockTransport(
            lambda request: httpx.Response(
                status_code,
                content=("\n".join(lines) + "\n").encode("utf-8"),
                headers={"content-type": "text/event-stream"},
            )
        )
        orig_client = httpx.AsyncClient

        def fake_client(*args, **kwargs):
            kwargs["transport"] = transport
            return orig_client(*args, **kwargs)

        return fake_client

    return collect


@pytest.mark.parametrize(
    "lines",
    [
        ["data: {not-json"],
        ["data: []"],
        ["data: {}"],
        ['data: {"type": "response.output_text.delta"}'],
        ['data: {"type": "response.completed", "response": []}'],
    ],
)
def test_openai_responses_raises_provider_error_on_malformed_sse(monkeypatch, lines):
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            content=("\n".join(lines) + "\n").encode("utf-8"),
            headers={"content-type": "text/event-stream"},
        )
    )
    orig_client = httpx.AsyncClient
    monkeypatch.setattr(
        "freefall.providers.openai_responses.httpx.AsyncClient",
        lambda *args, **kwargs: orig_client(*args, transport=transport, **kwargs),
    )

    provider = OpenAIResponses(api_key="test-key")

    async def run():
        return [chunk async for chunk in provider.stream([Message("user", "hi")])]

    with pytest.raises(ProviderError):
        asyncio.run(run())


def test_openai_responses_wraps_transport_errors(monkeypatch):
    def boom(request):
        raise httpx.ConnectError("connection refused", request=request)

    transport = httpx.MockTransport(boom)
    orig_client = httpx.AsyncClient
    monkeypatch.setattr(
        "freefall.providers.openai_responses.httpx.AsyncClient",
        lambda *args, **kwargs: orig_client(*args, transport=transport, **kwargs),
    )

    provider = OpenAIResponses(api_key="test-key")

    async def run():
        return [chunk async for chunk in provider.stream([Message("user", "hi")])]

    with pytest.raises(ProviderError, match="ConnectError"):
        asyncio.run(run())
