"""A WAV's declared sample rate is data from the file, and read_wav trusted it.

A file that declares 0 Hz read back cleanly and then died two calls later:
`wav_chunks` computes its chunk step from the rate, so `range()` was called with
a step of 0 ("range() arg 3 must not be zero"), and `resample` divides by the
source rate. `write_wav` has always refused a rate below 1; the read side did
not."""

import asyncio
import struct

import pytest

from freefall.audio.sources import read_wav, resample, wav_chunks


def wav_bytes(rate: int, channels: int = 1, frames: int = 100) -> bytes:
    """A mono 16-bit WAV header the way a tool with a bad header would write it."""
    data = b"\x00\x01" * frames
    block = channels * 2
    fmt = struct.pack("<HHIIHH", 1, channels, rate, rate * block, block, 16)
    body = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt + b"data" + struct.pack("<I", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


def test_a_wav_that_declares_zero_hz_is_refused_by_name(tmp_path):
    path = tmp_path / "zero-rate.wav"
    path.write_bytes(wav_bytes(0))
    with pytest.raises(ValueError, match="sample rate must be positive"):
        read_wav(path)


def test_a_zero_rate_wav_does_not_reach_the_chunk_step(tmp_path):
    path = tmp_path / "zero-rate.wav"
    path.write_bytes(wav_bytes(0))

    async def go():
        return [chunk async for chunk in wav_chunks(path, realtime=False)]

    with pytest.raises(ValueError, match="sample rate must be positive"):
        asyncio.run(go())


def test_a_normal_wav_still_reads_and_chunks(tmp_path):
    path = tmp_path / "ok.wav"
    path.write_bytes(wav_bytes(24000))

    async def go():
        return [chunk async for chunk in wav_chunks(path, realtime=False)]

    pcm, rate = read_wav(path)
    assert rate == 24000
    assert pcm == b"\x00\x01" * 100
    assert asyncio.run(go()) == [(pcm, 24000)]


def test_resample_refuses_a_zero_rate_instead_of_dividing_by_it():
    with pytest.raises(ValueError, match="sample rates must be positive"):
        resample(b"\x00\x01\x02\x03", 0, 16000)
    with pytest.raises(ValueError, match="sample rates must be positive"):
        resample(b"\x00\x01\x02\x03", 16000, 0)


def test_resample_still_works_between_real_rates():
    assert resample(b"\x00\x01\x02\x03", 16000, 16000) == b"\x00\x01\x02\x03"
    assert resample(b"\x00\x00\x00\x00\x00\x00", 24000, 16000) == b"\x00\x00\x00\x00"
