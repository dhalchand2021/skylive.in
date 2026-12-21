"""Unit tests for OpenAIResponses malformed SSE and HTTP error handling."""

import asyncio

import httpx
import pytest

from freefall.providers import _http
from freefall.providers.base import Message, ProviderError
from freefall.providers.openai_responses import OpenAIResponses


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

    async def run():
        async with httpx.AsyncClient(transport=transport) as c:
            monkeypatch.setattr(_http, "client", lambda _base="": c)
            monkeypatch.setattr("freefall.providers.openai_responses.client", lambda _base="": c)
            provider = OpenAIResponses(api_key="test-key")
            return [chunk async for chunk in provider.stream([Message("user", "hi")])]

    with pytest.raises(ProviderError):
        asyncio.run(run())


def test_openai_responses_wraps_transport_errors(monkeypatch):
    def boom(request):
        raise httpx.ConnectError("connection refused", request=request)

    transport = httpx.MockTransport(boom)

    async def run():
        async with httpx.AsyncClient(transport=transport) as c:
            monkeypatch.setattr(_http, "client", lambda _base="": c)
            monkeypatch.setattr("freefall.providers.openai_responses.client", lambda _base="": c)
            provider = OpenAIResponses(api_key="test-key")
            return [chunk async for chunk in provider.stream([Message("user", "hi")])]

    with pytest.raises(ProviderError, match="ConnectError"):
        asyncio.run(run())
