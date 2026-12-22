"""Flushing mid-utterance must leave the VAD exactly as it is between natural utterances."""

from array import array
from math import pi, sin

from freefall.audio.vad import EnergyVAD


def _tone(ms: int, freq: float = 500.0) -> bytes:
    return array("h", (round(4600 * sin(2 * pi * freq * i / 16000)) for i in range(16 * ms))).tobytes()


def _quiet_tone(ms: int) -> bytes:
    # ~-38 dBFS: voiced, but far under a loud utterance's ~-20 dBFS peak.
    return array("h", (round(583 * sin(2 * pi * 500 * i / 16000)) for i in range(16 * ms))).tobytes()


def test_flush_resets_onset_tracking_like_a_natural_end():
    """After flush, speech must need a full start_ms again, not inherit the flushed window."""
    vad = EnergyVAD(rate=16000)
    assert [e.kind for e in vad.feed(_tone(90))] == ["start"]
    (end,) = vad.flush()
    assert end.kind == "end" and end.pcm

    # A natural end clears onset tracking; flush must too, or the carried counter opens
    # the next utterance on its very first chunk.
    assert vad.feed(_tone(10)) == [], "flush left onset tracking running: 10 ms alone opened"
    assert vad.feed(_tone(70)) == [], "flush must reset onset tracking: 10+70 ms below start_ms"
    (start,) = vad.feed(_tone(20))
    assert start.kind == "start"


def test_flush_clears_pre_roll():
    """Pre-roll captures audio before the start, not the tail of the flushed utterance."""
    vad = EnergyVAD(rate=16000)
    first = _tone(90, freq=800.0)
    vad.feed(first)
    vad.flush()

    # Speech again within the pre-roll window: the ring still holds the flushed
    # utterance's tail, and an unflushed reset would leak it into the new snapshot.
    second = _tone(120)
    events = vad.feed(second)
    (start,) = [e for e in events if e.kind == "start"]
    assert first not in vad.utterance(), (
        "pre-roll must hold audio before the new start, not the flushed utterance's audio"
    )


def test_flush_resets_peak_db_so_noise_escape_stays_armed():
    """A flushed loud utterance must not reclassify the next soft one as steady noise."""
    vad = EnergyVAD(rate=16000, noise_escape_ms=300)
    vad.feed(_tone(90))
    vad.flush()

    # Soft speech after a flushed loud one: with the peak carried over, every chunk sits
    # 10+ dB under the stale maximum, the steady-noise escape arms from the first chunk,
    # and the utterance is cut off while the speaker is still talking.
    vad.feed(_quiet_tone(90))
    events = [e.kind for e in vad.feed(_quiet_tone(320))]
    assert "end" not in events, "noise escape fired from the flushed utterance's stale peak"


def test_flush_discards_an_unopened_candidate():
    """Flush mid-candidate drops the onset count: the next utterance opens on full fresh audio."""
    vad = EnergyVAD(rate=16000)
    assert vad.feed(_tone(60)) == []
    assert vad.flush() == []
    assert vad.feed(_tone(30)) == [], "the flushed candidate carried over: 30 ms alone opened"


def test_flush_clears_the_stale_peak_of_an_unopened_candidate():
    """A flushed candidate's peak must not arm the noise escape against the next soft utterance."""
    vad = EnergyVAD(rate=16000, noise_escape_ms=300)
    assert vad.feed(_tone(60)) == []
    assert vad.flush() == []
    vad.feed(_quiet_tone(90))
    events = [e.kind for e in vad.feed(_quiet_tone(320))]
    assert "end" not in events, "noise escape fired from the flushed candidate's stale peak"


def test_flush_drops_the_candidate_pre_roll():
    """After a flushed candidate the pre-roll ring holds only audio from after the flush."""
    vad = EnergyVAD(rate=16000)
    stale = _tone(60, freq=800.0)
    vad.feed(stale)
    assert vad.flush() == []
    vad.feed(_tone(40))
    vad.feed(_tone(50))
    assert stale not in vad.utterance(), "the flushed candidate's audio leaked into the new utterance's pre-roll"
