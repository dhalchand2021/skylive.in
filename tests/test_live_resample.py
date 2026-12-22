"""Resampling mic audio never crashes on a short or truncated chunk."""

from freefall.live.base import resample_pcm16


def test_a_chunk_with_no_whole_sample_resamples_to_nothing():
    # One byte is half a PCM16 sample: there is no sample to resample.
    assert resample_pcm16(b"\x01", 24000, 16000) == b""


def test_a_truncated_last_sample_is_dropped_not_read_past_the_end():
    out = resample_pcm16(b"\x01\x00\x02", 24000, 16000)
    assert len(out) % 2 == 0 and out
