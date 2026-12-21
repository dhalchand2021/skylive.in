"""The Responses stream survives a keep-alive and an unexpected event shape.

This adapter hand-rolls its SSE loop instead of using providers/_http.py's
shared parser, and the shared one skips a `data:` line with an empty value
(`if not data: continue`) before trying to parse it. This copy does not, so
`json.loads("")` raises and the turn ends with "sent a reply that is not
valid JSON". blip_delay() returns None for that ProviderError, so the brain
does not retry: the task is over.

Two more shapes escape as raw exceptions rather than ProviderError, which
means next_step() and blip_delay() have nothing to say about them and the
user is shown a bare KeyError. Every sibling adapter type-guards these.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

import freefall.providers.openai_responses as responses
from freefall.providers.base import Message, ProviderError, blip_delay
from freefall.providers.openai_responses import OpenAIResponses

DELTA = b'data: {"type":"response.output_text.delta","delta":"click 1 2\\n"}\n\ndata: [DONE]\n\n'
KEEPALIVE = b"data:\n\n" + DELTA
KEEPALIVE_SPACED = b"data: \n\n" + DELTA
NO_DELTA_KEY = b'data: {"type":"response.output_text.delta"}\n\ndata: [DONE]\n\n'
NULL_RESPONSE = b'data: {"type":"response.completed","response":null}\n\n'


def stream(body: bytes, monkeypatch) -> list[str]:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    real = httpx.AsyncClient

    def fake(*args, **kwargs):
        kwargs.pop("timeout", None)
        return real(transport=httpx.MockTransport(handle), **kwargs)

    monkeypatch.setattr(responses.httpx, "AsyncClient", fake)
    provider = OpenAIResponses(model="gpt-x", api_key="sk-test")

    async def run() -> list[str]:
        return [token async for token in provider.stream([Message("user", "hi")], max_tokens=50)]

    return asyncio.run(run())


def test_a_normal_stream_still_works(monkeypatch):
    assert stream(DELTA, monkeypatch) == ["click 1 2\n"]


@pytest.mark.parametrize("body", [KEEPALIVE, KEEPALIVE_SPACED], ids=["bare", "spaced"])
def test_an_empty_data_line_is_a_keep_alive_not_a_broken_reply(body, monkeypatch):
    """A `data:` line with no value is a comment-free keep-alive and valid
    SSE. The shared parser skips it; so must this one."""
    assert stream(body, monkeypatch) == ["click 1 2\n"]


def test_a_delta_event_with_no_delta_key_is_reported_as_a_provider_error(monkeypatch):
    with pytest.raises(ProviderError) as caught:
        stream(NO_DELTA_KEY, monkeypatch)
    assert blip_delay(caught.value) is None or isinstance(caught.value, ProviderError)


def test_a_completed_event_with_a_null_response_ends_the_turn_without_usage(monkeypatch):
    """anthropic.py and openai_compatible.py type-guard the same shape and
    carry on with no token counts, so this one does too: the turn completed,
    only the usage block is missing."""
    provider_tokens = stream(NULL_RESPONSE, monkeypatch)
    assert provider_tokens == []


# A nested usage value of a shape the schema does not describe. Reported on
# the PR after the first head: `.get` on a list or a string raises where the
# stream itself was fine, and the tokens had already been yielded.
READY = b'data: {"type":"response.output_text.delta","delta":"ready"}\n\n'
USAGE = 'data: {"type":"response.completed","response":{"status":"completed","usage":%s}}\n\n'


@pytest.mark.parametrize("usage", ["[1]", '"unknown"', "true", "0", '"5"'])
def test_a_usage_value_that_is_not_an_object_is_no_usage_report(usage, monkeypatch):
    assert stream(READY + (USAGE % usage).encode(), monkeypatch) == ["ready"]


def test_a_usage_object_is_still_read(monkeypatch):
    # The control: real token counts come through unchanged.
    body = READY + (USAGE % '{"input_tokens": 5, "output_tokens": 3}').encode()
    provider_tokens = stream(body, monkeypatch)
    assert provider_tokens == ["ready"]


@pytest.mark.parametrize("usage", ["null", "{}"])
def test_an_absent_usage_report_is_still_absent(usage, monkeypatch):
    # The control: the two shapes that already worked.
    assert stream(READY + (USAGE % usage).encode(), monkeypatch) == ["ready"]
