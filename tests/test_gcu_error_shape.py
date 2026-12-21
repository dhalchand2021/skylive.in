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
# Only a code, which is what a gateway in front of the API tends to send.
CODE_ERROR = b'data: {"error":{"code":429}}\n\n'
# An object with nothing in it, and the two scalars left: all three have no
# status to report, so all three have to say so rather than say nothing.
EMPTY_ERROR = b'data: {"error":{}}\n\n'
NULL_ERROR = b'data: {"error":null}\n\n'
NUMBER_ERROR = b'data: {"error":502}\n\n'


def drain(provider, body: bytes, monkeypatch) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    monkeypatch.setattr(_http, "client", lambda base_url="": client)

    async def run() -> None:
        async for _ in provider.stream([Message("user", "hi")], max_tokens=50):
            pass

    asyncio.run(run())


# What the message has to end with. Raised on review: raising the right
# exception with the wrong text loses the only thing in it the user can act
# on, and a change that drops the provider's status while still raising
# ProviderError would pass a check that only names the exception.
CASES = [
    (STRING_ERROR, "unknown", "string"),
    (LIST_ERROR, "unknown", "list"),
    (OBJECT_ERROR, "RESOURCE_EXHAUSTED", "object"),
    (CODE_ERROR, "429", "code only"),
    (EMPTY_ERROR, "unknown", "empty object"),
    (NULL_ERROR, "unknown", "null"),
    (NUMBER_ERROR, "unknown", "number"),
]
IDS = [c[2] for c in CASES]


@pytest.mark.parametrize("body,status,_id", CASES, ids=IDS)
def test_computer_use_reports_an_error_of_any_shape(body, status, _id, monkeypatch):
    provider = GeminiComputerUseProvider(model="gemini-x", api_key="test")
    with pytest.raises(ProviderError) as e:
        drain(provider, body, monkeypatch)
    assert str(e.value) == f"Gemini Computer Use error: {status}", str(e.value)


# The plain adapter's own answers, which are not the same answers. It reads
# `err.get("status", "unknown")` with no `code` fallback and appends the
# message, so the two agree on every shape that has a status or has neither,
# and differ on an error carrying only a code. Written out rather than
# derived, because a test that assumed they matched is how the difference
# stayed invisible.
PLAIN = {
    "string": "Gemini error: unknown",
    "list": "Gemini error: unknown",
    "object": "Gemini error: RESOURCE_EXHAUSTED: quota",
    "code only": "Gemini error: unknown",
    "empty object": "Gemini error: unknown",
    "null": "Gemini error: unknown",
    "number": "Gemini error: unknown",
}


@pytest.mark.parametrize("body,status,label", CASES, ids=IDS)
def test_the_plain_gemini_adapter_already_refuses_every_shape(body, status, label, monkeypatch):
    """The behaviour this change copies: every shape is a ProviderError there
    and none is an AttributeError, which is the property being brought over."""
    provider = GeminiProvider(model="gemini-x", api_key="test", base_url="https://g.example/v1")
    with pytest.raises(ProviderError) as e:
        drain(provider, body, monkeypatch)
    assert str(e.value) == PLAIN[label], str(e.value)


def test_the_one_shape_the_two_adapters_read_differently() -> None:
    """Stated so it is not mistaken for agreement. An error carrying only a
    code reads as 429 here and as unknown in the plain adapter, because that
    one has no code fallback. That is a gap in the plain adapter rather than
    in this change, and widening it is not this branch's business, but a
    reader comparing the two should find it written down."""
    differ = [label for body, status, label in CASES if PLAIN[label] != f"Gemini error: {status}"]
    assert differ == ["object", "code only"], differ


def test_a_status_is_preferred_to_a_code(monkeypatch):
    """Both present: `status` wins, which is the order the plain adapter uses
    and the one a reader of the API docs would expect. A test that only
    checked for a ProviderError would not notice the two swapping."""
    body = b'data: {"error":{"code":429,"status":"RESOURCE_EXHAUSTED"}}\n\n'
    provider = GeminiComputerUseProvider(model="gemini-x", api_key="test")
    with pytest.raises(ProviderError) as e:
        drain(provider, body, monkeypatch)
    assert str(e.value) == "Gemini Computer Use error: RESOURCE_EXHAUSTED"
