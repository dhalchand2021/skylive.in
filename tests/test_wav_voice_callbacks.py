"""A short last WAV chunk must not delay the final transcript."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from freefall.audio import FakeSTT, VoicePipeline, sources, voice


@pytest.mark.parametrize(
    "speech_ms, silence_ms, at_eof",
    [pytest.param(301, 0, True, id="eof"), pytest.param(120, 500, False, id="silence")],
)
def test_realtime_wav_final_follows_the_last_sample(tmp_path, monkeypatch, speech_ms, silence_ms, at_eof):
    rate = 16_000
    pcm = b"\x00\x20" * (rate * speech_ms // 1000) + bytes(2 * rate * silence_ms // 1000)
    path = tmp_path / "speech.wav"
    sources.write_wav(path, pcm, rate)

    # Give the source and pipeline the same clock, without changing the event loop's clock.
    start = now = 10.0

    async def sleep(delay):
        nonlocal now
        now += delay

    loop = SimpleNamespace(time=lambda: now)
    monkeypatch.setattr(sources, "asyncio", SimpleNamespace(get_running_loop=lambda: loop, sleep=sleep))
    monkeypatch.setattr(voice, "time", SimpleNamespace(monotonic=loop.time, perf_counter=loop.time))

    exhausted = False

    async def chunks():
        nonlocal exhausted
        async for chunk in sources.wav_chunks(path, realtime=True, chunk_ms=30):
            yield chunk
        # Silence closes the utterance on the last chunk. Speech alone needs the EOF flush.
        exhausted = True

    finals = []
    transcript = "folder" if at_eof else "calendar"
    stt = FakeSTT(transcript)
    stt.transcribe = AsyncMock(wraps=stt.transcribe)
    pipe = VoicePipeline(stt, None, on_final=lambda text: finals.append((text, now - start, exhausted)))
    (event,) = asyncio.run(pipe.run(chunks()))

    expected = pytest.approx((speech_ms + silence_ms) / 1000)
    stt.transcribe.assert_awaited_once_with(pcm, rate)
    assert finals == [(transcript, expected, at_eof)]
    assert (event.kind, event.text, event.t) == ("final", transcript, expected)
