"""A stalled push to talk may never send its end. Use one session and a controlled receive clock."""

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from freefall.config import Config
from freefall.server.session import HEADER, Session
from test_early_stt import quiet, tone, voiced

END = '{"type":"input.audio.end","data":{}}'


@asynccontextmanager
async def recording(early="off"):
    s = Session(Config(provider="fake", decider="fake", stt="fake", stt_early=early))
    clock = SimpleNamespace(now=0.0)
    s.clock.now = lambda: clock.now
    s.emit = AsyncMock()
    s.start = AsyncMock()
    s.transcribe = AsyncMock(return_value="")
    try:
        yield s, clock
    finally:
        await s.close()


async def release(s):
    await s.receive(END)
    if s.transcription is not None:
        await s.transcription


@pytest.mark.parametrize(
    "first, second, expired",
    [
        (0, 11.999, False),
        (0, 12.0, True),
        (0, 12.001, True),
        (12.999, 24.999, True),
        (12.999, 24.998999999, False),
    ],
)
def test_only_fresh_pcm_reaches_transcription(first, second, expired):
    async def run():
        async with recording() as (s, clock):
            a, b = voiced(40), tone(80, -16)
            clock.now = first
            s.media(HEADER.pack(2, 0, 1) + a)
            clock.now = second
            s.media(HEADER.pack(2, 0, 2) + b)  # same client timestamp
            await release(s)
            s.transcribe.assert_awaited_once()
            expected = b if expired else a + b
            assert s.transcribe.await_args.args[0] == expected

    asyncio.run(run())


def test_an_empty_tap_after_a_stall_cannot_submit_the_old_audio():
    async def run():
        async with recording() as (s, clock):
            s.media(HEADER.pack(2, 0, 1) + voiced(40))
            clock.now = 11
            s.media(HEADER.pack(2, 0, 2))  # a header alone cannot keep a recording alive
            clock.now = 12
            await release(s)
            s.transcribe.assert_not_awaited()
            s.emit.assert_awaited_once_with("error", code="audio_empty", message="No audio: hold the talk keys")

    asyncio.run(run())


def test_quiet_packets_keep_a_long_recording_together():
    async def run():
        async with recording() as (s, clock):
            s.media(HEADER.pack(2, 0, 1) + voiced(40))
            for i in range(1, 4):
                clock.now = i * 6
                s.media(HEADER.pack(2, i * 1000, i + 1) + quiet(40))
            clock.now += 6
            await release(s)
            s.transcribe.assert_awaited_once_with(voiced(40) + quiet(120))

    asyncio.run(run())


def test_a_silent_retry_cannot_use_the_abandoned_early_transcript(monkeypatch):
    async def run():
        finished = asyncio.Event()

        async def transcribe(pcm, rate):
            finished.set()
            return "the abandoned request"

        monkeypatch.setattr("freefall.server.session.make_stt", lambda *_: SimpleNamespace(transcribe=transcribe))
        async with recording(early="on") as (s, clock):
            s.media(HEADER.pack(2, 0, 1) + voiced(600) + quiet(400))
            await asyncio.wait_for(finished.wait(), 2)
            clock.now = 12
            s.media(HEADER.pack(2, 0, 2) + quiet(40))
            await release(s)
            s.start.assert_not_awaited()
            s.transcribe.assert_not_awaited()
            s.emit.assert_awaited_once_with("error", code="audio", message="No speech heard")

    asyncio.run(run())


def test_a_gap_cannot_cancel_an_early_transcript_already_handed_to_listen(monkeypatch):
    async def run():
        started, finish = asyncio.Event(), asyncio.Event()

        async def transcribe(pcm, rate):
            started.set()
            await finish.wait()
            return "the submitted request"

        monkeypatch.setattr("freefall.server.session.make_stt", lambda *_: SimpleNamespace(transcribe=transcribe))
        async with recording(early="on") as (s, clock):
            s.media(HEADER.pack(2, 0, 1) + voiced(600) + quiet(400))
            await started.wait()
            await s.receive(END)
            first = s.transcription
            clock.now = 13
            s.media(HEADER.pack(2, 0, 2) + voiced(40))
            await s.receive(END)
            s.emit.assert_awaited_once_with("error", code="audio_busy", message="Still transcribing, try again")
            assert s.transcription is first and not first.done()
            finish.set()
            await first
            s.start.assert_awaited_once_with("the submitted request", user=True)

    asyncio.run(asyncio.wait_for(run(), 3))


def test_the_tail_of_an_overlong_recording_stays_rejected_until_release(monkeypatch):
    monkeypatch.setattr("freefall.server.session.MAX_TALK_S", 1)

    async def run():
        async with recording() as (s, clock):
            s.media(HEADER.pack(2, 0, 1) + voiced(1001))
            clock.now = 13
            s.media(HEADER.pack(2, 0, 2) + voiced(40))
            await release(s)
            s.transcribe.assert_not_awaited()
            s.emit.assert_awaited_once_with("error", code="audio", message="Over 1 s. Say it in parts.")
            s.media(HEADER.pack(2, 0, 3) + voiced(80))
            await release(s)
            s.transcribe.assert_awaited_once_with(voiced(80))

    asyncio.run(run())
