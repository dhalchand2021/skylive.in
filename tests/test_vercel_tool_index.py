"""A tool call whose index is null or not a number does not kill the turn.

`int(tc.get("index", len(calls)))` reads the default only when the key is
absent. A gateway that streams `"index": null`, or a string that is not a
number, sends that value straight into int(). The accumulated calls are only
flushed after the loop, so the raw TypeError discards every tool call the
turn had collected so far, not just the odd one.
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from freefall.providers import _http
from freefall.providers.base import Message, ToolSpec
from freefall.providers.vercel import VercelProvider

TOOLS = (
    ToolSpec(
        name="commands",
        description="run lines",
        parameters={"type": "object", "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}}},
    ),
)


def body(index_json: str) -> bytes:
    return (
        b'data: {"choices":[{"delta":{"tool_calls":[{"index":'
        + index_json.encode()
        + b',"function":{"name":"commands","arguments":"{}"}}]}}]}\n\n'
        b"data: [DONE]\n\n"
    )


def delta(index_json: str | None, *, name: str | None = None, arguments: str = "") -> bytes:
    """One streamed tool-call delta. `index_json` of None leaves the key out
    altogether, which is the one shape the original default was written for."""
    call = [] if index_json is None else [f'"index":{index_json}']
    fn = []
    if name is not None:
        fn.append(f'"name":"{name}"')
    if arguments:
        fn.append('"arguments":' + json.dumps(arguments))
    call.append('"function":{' + ",".join(fn) + "}")
    return ('data: {"choices":[{"delta":{"tool_calls":[{' + ",".join(call) + "}]}}]}\n\n").encode()


DONE = b"data: [DONE]\n\n"


def lines(raw: bytes, monkeypatch) -> list[str]:
    """The command lines the provider produced, in order."""
    return [line for line in "".join(drain(raw, monkeypatch)).split("\n") if line.strip()]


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


# Raised on review: `len(calls)` is not a free slot. It is the count of slots
# taken, and the indices a gateway sends do not have to start at 0 or run
# without gaps.
def test_two_calls_both_come_out_when_the_second_index_is_null(monkeypatch):
    """The reported case. The first call arrives as index 1, so `len(calls)`
    is 1, and a following null index named slot 1 again: the two calls merged
    into one, their names concatenated to "commandscommands" and their
    arguments to two JSON objects back to back, so neither line survived."""
    raw = delta("1", name="commands", arguments='{"x": 1, "y": 2}')
    raw += delta("null", name="commands", arguments='{"x": 3, "y": 4}')
    out = lines(raw + DONE, monkeypatch)
    assert out == ["commands 1 2", "commands 3 4"], out


@pytest.mark.parametrize("second", ["null", '"not a number"', None], ids=["null", "string", "absent"])
def test_a_second_call_without_a_usable_index_is_not_merged_into_the_first(monkeypatch, second):
    """Every spelling of "no index" on the second call, against a first index
    that is not 0. All three used to collide with it."""
    raw = delta("3", name="commands", arguments='{"x": 1, "y": 2}')
    raw += delta(second, name="commands", arguments='{"x": 3, "y": 4}')
    out = lines(raw + DONE, monkeypatch)
    assert out == ["commands 1 2", "commands 3 4"], out


@pytest.mark.parametrize("index_json", ["0", "null", '"not a number"', None], ids=["number", "null", "string", "absent"])
def test_an_argument_split_across_chunks_is_one_call(monkeypatch, index_json):
    """The other half of the review. The gateway sends a call's arguments in
    pieces, and only the first piece carries the name. With no usable index
    `len(calls)` opened a second slot for the continuation, so one call came
    out as two lines, each holding half a JSON object and neither parsing."""
    raw = delta(index_json, name="commands", arguments='{"x": 1,')
    raw += delta(index_json, arguments=' "y": 2}')
    out = lines(raw + DONE, monkeypatch)
    assert out == ["commands 1 2"], out


def test_a_split_argument_and_a_second_call_keep_their_own_slots(monkeypatch):
    """Both at once, which is the ordering that needs the name to tell them
    apart: a continuation with no index must join the call above it, and a
    named delta with no index must start a new one."""
    raw = delta("2", name="commands", arguments='{"x": 1,')
    raw += delta(None, arguments=' "y": 2}')
    raw += delta(None, name="commands", arguments='{"x": 3,')
    raw += delta(None, arguments=' "y": 4}')
    out = lines(raw + DONE, monkeypatch)
    assert out == ["commands 1 2", "commands 3 4"], out


def test_ordinary_indices_still_order_the_calls(monkeypatch):
    """The control: a gateway that numbers its calls properly is untouched,
    and the lines come out in index order rather than arrival order."""
    raw = delta("1", name="commands", arguments='{"x": 3, "y": 4}')
    raw += delta("0", name="commands", arguments='{"x": 1, "y": 2}')
    out = lines(raw + DONE, monkeypatch)
    assert out == ["commands 1 2", "commands 3 4"], out


def test_a_call_with_no_name_at_all_is_not_yielded(monkeypatch):
    """The other control: the flush skips a slot with no name, so a stream of
    pure argument fragments and no name produces nothing rather than a bare
    line. This is what makes the continuation rule safe to apply from the
    first delta onwards."""
    assert lines(delta(None, arguments='{"x": 1}') + DONE, monkeypatch) == []
