"""#2333: the start and hangover counters follow PCM chunk boundaries."""

import array
import math

from freefall.audio import EnergyVAD

RATE = 16000


def tone(seconds, amp=8000.0, freq=440):
    n = int(RATE * seconds)
    return array.array("h", (int(amp * math.sin(2 * math.pi * freq * i / RATE)) for i in range(n))).tobytes()


def silence(seconds):
    return b"\x00\x00" * int(RATE * seconds)


def feed(pcm, chunk_ms):
    step = RATE * chunk_ms // 1000 * 2
    vad = EnergyVAD(rate=RATE)
    events = []
    for i in range(0, len(pcm), step):
        events.extend(vad.feed(pcm[i : i + step]))
    events.extend(vad.flush())
    return events


def test_a_60ms_tone_never_opens_a_90ms_utterance():
    """The same PCM must decide the same way at every chunk size: 60 ms of
    tone is under the default start_ms=90, so no utterance opens."""
    pcm = silence(0.5) + tone(0.06) + silence(1.0)
    for chunk_ms in (10, 20, 30, 40):
        kinds = [e.kind for e in feed(pcm, chunk_ms)]
        assert "start" not in kinds, (chunk_ms, kinds)


def test_a_120ms_tone_opens_at_every_chunk_size():
    pcm = silence(0.5) + tone(0.12) + silence(1.0)
    for chunk_ms in (10, 20, 30, 40):
        kinds = [e.kind for e in feed(pcm, chunk_ms)]
        assert "start" in kinds and "end" in kinds, (chunk_ms, kinds)


def test_a_word_split_across_chunks_stays_in_the_utterance():
    """The utterance carries every byte fed while it was open, whatever the
    chunk boundaries were."""
    word1, word2 = tone(0.3, freq=440), tone(0.3, freq=880)
    pre = silence(0.6)
    pad = (4096 - (len(pre + word1) % 4096)) % 4096
    stream = pre + b"\x00\x00" * (pad // 2) + word1 + word2 + silence(1.2)
    events = feed(stream, 4096 // (RATE * 2 // 1000) // 1000 or 128)  # ~4096-byte frames
    ends = [e for e in events if e.kind == "end"]
    assert ends, [e.kind for e in events]
    assert word2[-3200:] in ends[-1].pcm
