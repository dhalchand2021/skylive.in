"""Replay tagged response completions without borrowing the next turn's boundary."""

import asyncio
import json
from contextlib import aclosing
from unittest.mock import AsyncMock, Mock

import pytest

from freefall.live.base import LiveEvent, Usage
from freefall.live.openai import OpenAIRealtimeBackend
from freefall.live.qwen import QwenOmniBackend


def done(response_id="A", event_id="a", tokens=3, status="completed"):
    event = {"type": "response.done", "response": {"status": status, "usage": {"input_tokens": tokens}}}
    if response_id is not None:
        event["response"]["id"] = response_id
    if event_id is not None:
        event["event_id"] = event_id
    return event


async def decode(backend_type, messages):
    backend = backend_type(api_key="fixture")
    replies = [*messages, {"type": "input_audio_buffer.speech_stopped"}]
    backend._ws = Mock(recv=AsyncMock(side_effect=map(json.dumps, replies)))
    async with aclosing(backend.events()) as stream:
        events = []
        async for event in stream:
            if event.kind == "activity":
                return events
            events.append(event)


@pytest.mark.parametrize(
    ("backend_type", "text_event"),
    [(OpenAIRealtimeBackend, "response.output_text.delta"), (QwenOmniBackend, "response.text.delta")],
)
def test_replayed_completion_does_not_end_the_next_reply(backend_type, text_event):
    first = done()
    messages = [
        first,
        {"type": text_event, "response_id": "B", "delta": "new "},
        first,
        {"type": text_event, "response_id": "B", "delta": "reply"},
        done("B", "b", 5),
    ]
    assert asyncio.run(decode(backend_type, messages)) == [
        LiveEvent("usage", usage=Usage(in_text=3)),
        LiveEvent("turn_complete"),
        LiveEvent("transcript_out", text="new "),
        LiveEvent("transcript_out", text="reply"),
        LiveEvent("usage", usage=Usage(in_text=5)),
        LiveEvent("turn_complete"),
    ]


@pytest.mark.parametrize("backend_type", [OpenAIRealtimeBackend, QwenOmniBackend])
@pytest.mark.parametrize(
    "messages",
    [
        [done(event_id=None)] * 2,
        [done(response_id=None)] * 2,
        [done(event_id="a"), done(event_id="b")],
        [done(response_id="A"), done(response_id="B")],
    ],
)
def test_apparently_distinct_completions_retain_the_previous_behavior(backend_type, messages):
    one_completion = [LiveEvent("usage", usage=Usage(in_text=3)), LiveEvent("turn_complete")]
    assert asyncio.run(decode(backend_type, messages)) == one_completion * 2


@pytest.mark.parametrize("backend_type", [OpenAIRealtimeBackend, QwenOmniBackend])
def test_completions_do_not_evict_recent_cancellations(backend_type):
    cancelled = done(status="cancelled")
    completions = [done(f"next-{n}", f"done-{n}") for n in range(64)]
    events = asyncio.run(decode(backend_type, [cancelled, *completions, cancelled]))
    assert sum(e.kind == "interrupted" for e in events) == 1
    assert sum(e.kind == "turn_complete" for e in events) == 65
