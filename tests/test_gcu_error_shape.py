"""A Gemini error field that is not an object is reported, not a crash.

providers/gemini.py guards this exact shape:

    if "error" in ev:
        err = ev["error"] if isinstance(ev["error"], dict) else {}

The Computer Use adapter calls .get() straight on the value, so a stream
carrying `data: {"error":"quota exceeded"}` raises AttributeError instead of
reporting a quota problem. AttributeError is not a ProviderError, so it also
bypasses the _drop_thinking_for_retry recovery path, which only catches
ProviderError.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

from freefall.providers import _http
from freefall.providers.base import ProviderError
from freefall.providers.gemini import GeminiProvider
from freefall.providers.gemini_computer_use import GeminiComputerUseProvider
from freefall.providers.base import Message

# A bare string where the API normally sends an object.
STRING_ERROR = b'data: {"error":"quota exceeded"}\n\n'
# A list, the other shape a front end can produce.
LIST_ERROR = b'data: {"error":["quota exceeded"]}\n\n'
OBJECT_ERROR = b'data: {"error":{"status":"RESOURCE_EXHAUSTED","message":"quota"}}\n\n'


def drain(provider, body: bytes, monkeypatch) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    monkeypatch.setattr(_http, "client", lambda base_url="": client)

    async def run() -> None:
        async for _ in provider.stream([Message("user", "hi")], max_tokens=50):
            pass

    asyncio.run(run())


@pytest.mark.parametrize("body", [STRING_ERROR, LIST_ERROR, OBJECT_ERROR], ids=["string", "list", "object"])
def test_computer_use_reports_an_error_of_any_shape(body, monkeypatch):
    provider = GeminiComputerUseProvider(model="gemini-x", api_key="test")
    with pytest.raises(ProviderError):
        drain(provider, body, monkeypatch)


@pytest.mark.parametrize("body", [STRING_ERROR, LIST_ERROR, OBJECT_ERROR], ids=["string", "list", "object"])
def test_the_plain_gemini_adapter_already_does(body, monkeypatch):
    """The behaviour this change copies, so the two stay in step."""
    provider = GeminiProvider(model="gemini-x", api_key="test", base_url="https://g.example/v1")
    with pytest.raises(ProviderError):
        drain(provider, body, monkeypatch)
