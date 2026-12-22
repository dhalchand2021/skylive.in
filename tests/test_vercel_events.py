"""A malformed Vercel AI Gateway stream event is a ProviderError, not a crash.

The gateway speaks OpenAI Chat Completions, so every field here is one the
gateway or a proxy in front of it can send with the wrong type. Each shape
below used to escape the adapter as a raw AttributeError, TypeError or
ValueError, or as a non-string text chunk that the planner failed to join
later, far from the cause.
"""

import asyncio
import json

import httpx
import pytest

from freefall.providers import _http
from freefall.providers.base import Message, ProviderError
from freefall.providers.vercel import VercelProvider

MSGS = [Message("system", "sys"), Message("user", "do it")]


def serve(monkeypatch, *events):
    """A provider whose gateway answers with exactly these SSE events."""
    body = b"".join(b"data: " + json.dumps(event).encode() + b"\n\n" for event in events)
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})
        )
    )
    monkeypatch.setattr(_http, "client", lambda base_url="": client)
    return VercelProvider("openai/gpt-5", "key", "https://gateway.test/v1")


def collect(provider):
    async def go():
        return [chunk async for chunk in provider.stream(MSGS, max_tokens=50)]

    return asyncio.run(go())


def test_a_choices_field_that_is_not_a_list_is_a_provider_error(monkeypatch):
    provider = serve(monkeypatch, {"choices": "nope"})
    with pytest.raises(ProviderError, match="vercel sent"):
        collect(provider)


def test_a_delta_that_is_not_an_object_is_a_provider_error(monkeypatch):
    provider = serve(monkeypatch, {"choices": [{"delta": "nope"}]})
    with pytest.raises(ProviderError, match="vercel sent"):
        collect(provider)


def test_a_choice_that_is_not_an_object_is_a_provider_error(monkeypatch):
    provider = serve(monkeypatch, {"choices": ["nope"]})
    with pytest.raises(ProviderError, match="vercel sent"):
        collect(provider)


def test_content_that_is_not_text_is_a_provider_error(monkeypatch):
    # Before the fix this yielded 5 to the planner, which then failed to join
    # the chunks: the error named neither the gateway nor the field.
    provider = serve(monkeypatch, {"choices": [{"delta": {"content": 5}}]})
    with pytest.raises(ProviderError, match="vercel sent"):
        collect(provider)


def test_a_tool_call_index_that_is_not_an_integer_is_a_provider_error(monkeypatch):
    # Two calls merged into one slot would build one command line from both.
    provider = serve(
        monkeypatch, {"choices": [{"delta": {"tool_calls": [{"index": "0", "function": {"name": "press"}}]}}]}
    )
    with pytest.raises(ProviderError, match="tool call index"):
        collect(provider)


def test_a_tool_call_that_is_not_an_object_is_a_provider_error(monkeypatch):
    provider = serve(monkeypatch, {"choices": [{"delta": {"tool_calls": ["nope"]}}]})
    with pytest.raises(ProviderError, match="vercel sent"):
        collect(provider)


def test_usage_that_is_not_an_object_is_ignored(monkeypatch):
    provider = serve(monkeypatch, {"choices": [], "usage": "lots"})
    assert collect(provider) == []
    assert provider.timing.input_tokens is None
    assert provider.timing.output_tokens is None


def test_token_counts_that_are_not_integers_are_not_stored(monkeypatch):
    # The run record adds these to ints, so a "12" from the gateway would
    # either be summed as text or raise where the record is written.
    provider = serve(monkeypatch, {"choices": [], "usage": {"prompt_tokens": "12", "completion_tokens": None}})
    assert collect(provider) == []
    assert provider.timing.input_tokens is None
    assert provider.timing.output_tokens is None


def test_an_error_event_without_a_message_still_names_the_gateway(monkeypatch):
    provider = serve(monkeypatch, {"error": {"code": 502}})
    with pytest.raises(ProviderError, match="vercel error: 502"):
        collect(provider)


def test_a_null_error_event_is_a_provider_error(monkeypatch):
    provider = serve(monkeypatch, {"error": None})
    with pytest.raises(ProviderError, match="vercel error"):
        collect(provider)


def test_text_tool_calls_and_usage_still_stream(monkeypatch):
    provider = serve(
        monkeypatch,
        {"choices": [{"delta": {"content": "click "}}]},
        {"choices": [{"delta": {"content": "here"}}]},
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"name": "press", "arguments": "{}"}}]}}]},
        {"choices": [], "usage": {"prompt_tokens": 3, "completion_tokens": 2}},
    )
    chunks = collect(provider)
    assert "".join(c for c in chunks if not c.startswith("\n")) == "click here"
    assert "press" in chunks[-1]
    assert provider.timing.input_tokens == 3
    assert provider.timing.output_tokens == 2


def test_a_tool_call_without_an_index_takes_the_next_slot(monkeypatch):
    provider = serve(
        monkeypatch, {"choices": [{"delta": {"tool_calls": [{"function": {"name": "press", "arguments": "{}"}}]}}]}
    )
    assert "press" in collect(provider)[-1]
