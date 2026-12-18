"""A tool call whose index is null or not a number does not kill the turn.

`int(tc.get("index", len(calls)))` reads the default only when the key is
absent. A gateway that streams `"index": null`, or a string that is not a
number, sends that value straight into int(). The accumulated calls are only
flushed after the loop, so the raw TypeError discards every tool call the
turn had collected so far, not just the odd one.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

from freefall.providers import _http
from freefall.providers.base import Message, ToolSpec
from freefall.providers.vercel import VercelProvider

TOOLS = (ToolSpec(name="commands", description="run lines", parameters={"type": "object", "properties": {}}),)


def body(index_json: str) -> bytes:
    return (
        b'data: {"choices":[{"delta":{"tool_calls":[{"index":'
        + index_json.encode()
        + b',"function":{"name":"commands","arguments":"{}"}}]}}]}\n\n'
        b"data: [DONE]\n\n"
    )


def drain(raw: bytes, monkeypatch) -> list[str]:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=raw, headers={"content-type": "text/event-stream"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    monkeypatch.setattr(_http, "client", lambda base_url="": client)
    provider = VercelProvider(model="m", api_key="test", base_url="https://v.example/v1")

    async def run() -> list[str]:
        return [chunk async for chunk in provider.stream([Message("user", "hi")], tools=TOOLS, max_tokens=50)]

    return asyncio.run(run())


@pytest.mark.parametrize("index_json", ["0", "null", '"not a number"'], ids=["number", "null", "string"])
def test_the_tool_call_survives_any_index(index_json, monkeypatch):
    """Whatever the index is, the call the model made must still come out."""
    out = "".join(drain(body(index_json), monkeypatch))
    assert "commands" in out, f"the tool call was lost for index {index_json}"
