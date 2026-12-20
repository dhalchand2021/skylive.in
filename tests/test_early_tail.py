"""The early transcript covers the whole recording, or it is not used.

`feed()` looks at whole 30 ms windows only: whatever is left over sits in
`_rest` until more audio arrives. When the recording ends there, that tail was
never examined, so a sound in the last few milliseconds was missing from the
early transcript and the transcript was used as the request anyway.
"""

from __future__ import annotations

import asyncio

import pytest

from freefall.audio.early import EarlyTranscriber
from test_early_stt import RATE, CountingSTT, quiet, tone, voiced

PIECE = RATE * 2 // 50  # 20 ms, the way a microphone delivers audio


def pieces(data: bytes) -> list[bytes]:
    return [data[i : i + PIECE] for i in range(0, len(data), PIECE)]


def run(*tail: bytes) -> str | None:
    """Speech, then a pause, then `tail`; the transcript the caller would use."""

    async def go():
        stt = CountingSTT()
        early = EarlyTranscriber(stt, RATE)
        audio = bytearray()
        for chunk in [*pieces(voiced(600)), *pieces(quiet(400)), *tail]:
            audio.extend(chunk)
            early.feed(chunk, audio)
        assert early.stats.started == 1
        return await early.take()

    return asyncio.run(go())


def test_a_pause_that_ends_the_recording_uses_the_early_transcript():
    assert run() == "search for jev"


def test_quiet_left_over_in_the_last_partial_window_keeps_it():
    assert run(quiet(10)) == "search for jev"


@pytest.mark.parametrize("ms", [4, 5, 10, 14, 16])
def test_a_sound_in_the_last_partial_window_drops_it(ms):
    # Shorter than a window, so `feed` never reached it before the recording ended.
    assert run(voiced(ms)) is None


def test_a_soft_sound_in_the_last_partial_window_drops_it_too():
    assert run(tone(10, -40)) is None


def test_a_sound_in_the_chunk_that_triggered_the_snapshot_is_covered():
    """The snapshot is the whole recording at that moment, so a partial sound in
    the same chunk that finished the pause is already in the early transcript:
    nothing arrived after it, so the early answer stands."""

    async def go():
        audio = bytearray()
        early = EarlyTranscriber(CountingSTT(), RATE)
        for chunk in [*pieces(voiced(600)), *pieces(quiet(240))]:
            audio.extend(chunk)
            early.feed(chunk, audio)
        assert early.stats.started == 0, "the pause is not long enough yet"

        last = quiet(240) + voiced(10)  # the pause finishes and the sound arrives together
        audio.extend(last)
        early.feed(last, audio)
        assert early.stats.started == 1
        return await early.take()

    assert asyncio.run(go()) == "search for jev"


def test_a_sound_that_fills_a_window_is_dropped_as_before():
    assert run(voiced(20)) is None
