"""Inspect the same WAV chunks and speech boundaries used by CLI voice input."""

from __future__ import annotations

from pathlib import Path

from .sources import wav_chunks
from .vad import EnergyVAD


async def inspect_voice(path: Path) -> dict:
    if not path.expanduser().is_file():
        raise ValueError("expected a WAV file")
    detector = None
    samples = 0
    detected = 0
    utterances = []
    async for chunk, rate in wav_chunks(path, realtime=False):
        if detector is None:
            detector = EnergyVAD(rate=rate)
        samples += len(chunk) // 2
        for event in detector.feed(chunk, emit_speech=False):
            if event.kind == "start":
                detected = round(event.t * 1000)
            elif event.kind == "end":
                utterances.append(dict(detected_ms=detected, end_ms=round(event.t * 1000), flushed=False))
    if detector is None:
        raise ValueError("empty WAV file")
    for event in detector.flush():
        utterances.append(dict(detected_ms=detected, end_ms=round(event.t * 1000), flushed=True))
    return dict(rate_hz=detector.rate, duration_ms=round(samples * 1000 / detector.rate), utterances=utterances)
