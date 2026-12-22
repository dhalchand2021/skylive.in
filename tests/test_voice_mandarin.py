"""A pause before a negation should not start a task with just the first clause."""

import asyncio
from types import SimpleNamespace

import pytest

from freefall import audio, cli
from freefall.brain import Brain
from freefall.config import Config
from freefall.decide.fake import FakeDecider

RATE = 24_000
# Different square waves let the recognizer report exactly which clauses it received.
HEAD = b"\x00\x10\x00\xf0" * (RATE // 200)
TAIL = b"\x00\x20\x00\xe0" * (RATE // 200)
PREFIX = "请 读 出 标题"  # enough tokens to be considered actionable as a partial
SUFFIX = "不要点击"
REQUEST = f"{PREFIX} {SUFFIX}"


def quiet(ms):
    return bytes(2 * RATE * ms // 1000)


async def chunks(pcm, chunk_ms):
    step = RATE * chunk_ms // 1000 * 2
    for i in range(0, len(pcm), step):
        yield pcm[i : i + step], RATE
        await asyncio.sleep(0)  # let even a fast partial or early transcript finish


class Recognizer:
    name = "fake:clauses"

    def __init__(self):
        self.calls = []

    async def transcribe(self, pcm, rate):
        self.calls.append(pcm)
        return " ".join(word for marker, word in [(HEAD, PREFIX), (TAIL, SUFFIX)] if marker in pcm)


@pytest.mark.parametrize("chunk_ms", [20, 30, 40])
@pytest.mark.parametrize("early", ["on", "off"])
def test_cli_waits_for_both_clauses(monkeypatch, chunk_ms, early):
    pcm = HEAD * 60 + quiet(560) + TAIL * 60 + quiet(900)
    stt = Recognizer()
    monkeypatch.setattr(audio, "make_stt", lambda *args: stt)
    monkeypatch.setattr(audio, "wav_chunks", lambda path, realtime: chunks(pcm, chunk_ms))
    cfg = Config(stt="fake:clauses", stt_language="ZH_CN", stt_early=early, partial_every_s=0)
    decider = FakeDecider({"addressed_to_agent": 1, "intent_complete": 1})
    finals = []
    brain = SimpleNamespace(add_utterance=finals.append)

    async def run():
        first = await cli._voice_start(SimpleNamespace(voice_file="synthetic.wav"), cfg, decider, brain, lambda _: None)
        await brain._voice_task
        return first

    assert asyncio.run(run()) == REQUEST
    assert not brain.task_from_partial  # a second request must not replace this one as a correction
    assert finals == [REQUEST]
    assert [call["text"] for call in decider.calls] == [REQUEST]
    if early == "on":
        assert HEAD in stt.calls[0] and TAIL not in stt.calls[0]
    assert HEAD in stt.calls[-1] and TAIL in stt.calls[-1]


def test_final_chunk_shorter_than_an_early_window_is_kept():
    # The file ends just as speech resumes, before the next 30 ms window fills.
    pcm = HEAD * 60 + quiet(540) + TAIL * 2
    stt = Recognizer()
    finals = []
    pipe = audio.VoicePipeline(stt, None, stt_language="zh", partial_every_s=60, early=True, on_final=finals.append)
    asyncio.run(pipe.run(chunks(pcm, 30)))
    assert finals == [REQUEST]
    assert stt.calls[-1] == pcm


def test_two_separate_requests_still_deliver_two_intents():
    intents, finals = [], []
    pipe = audio.VoicePipeline(
        Recognizer(), None, stt_language="zh", early=True, on_intent=intents.append, on_final=finals.append
    )
    pcm = HEAD * 60 + quiet(600) + TAIL * 60  # second request closes on flush
    asyncio.run(pipe.run(chunks(pcm, 30)))
    assert intents == finals == [PREFIX, SUFFIX]


def test_next_request_does_not_overwrite_a_task_from_a_final_transcript(monkeypatch):
    pcm = HEAD * 60 + quiet(600) + TAIL * 60
    monkeypatch.setattr(audio, "mic_chunks", lambda: chunks(pcm, 30))
    monkeypatch.setattr(audio, "make_stt", lambda *args: Recognizer())
    cfg = Config(stt="fake:clauses", stt_language="zh")
    brain = SimpleNamespace(transcript=[], feedback=[])
    brain.add_utterance = lambda text: Brain.add_utterance(brain, text)

    async def run():
        brain.task = await cli._voice_start(SimpleNamespace(voice_file=None), cfg, None, brain, lambda _: None)
        await brain._voice_task

    asyncio.run(run())
    assert brain.transcript == [PREFIX, SUFFIX]
    assert brain.task == PREFIX
    assert not brain.feedback


def test_a_slow_early_transcript_cannot_bypass_the_final_decision():
    async def transcribe(pcm, rate):
        if TAIL not in pcm:
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                return PREFIX  # the superseded request completed during cancellation
        return REQUEST

    decider = FakeDecider({"addressed_to_agent": 0.1, "intent_complete": 1})
    intents = []
    pipe = audio.VoicePipeline(
        SimpleNamespace(transcribe=transcribe), decider, stt_language="zh-CN", early=True, on_intent=intents.append
    )
    pcm = HEAD * 60 + quiet(540) + TAIL * 60 + quiet(900)
    events = asyncio.run(asyncio.wait_for(pipe.run(chunks(pcm, 30)), 2))
    assert not intents
    assert [(e.kind, e.text) for e in events] == [("ignored", REQUEST)]


@pytest.mark.parametrize("language", ["", "auto", "en-US", "ru"])
def test_other_languages_keep_partial_intents_and_close_after_500_ms(language):
    intents, finals = [], []
    pipe = audio.VoicePipeline(
        Recognizer(), None, stt_language=language, partial_every_s=0, on_intent=intents.append, on_final=finals.append
    )

    async def stream():
        yield HEAD * 10, RATE
        yield HEAD * 10, RATE
        await asyncio.sleep(0)
        assert intents == [PREFIX] and not finals
        yield quiet(500), RATE
        assert finals == [PREFIX]  # closed before flush

    asyncio.run(pipe.run(stream()))


HUM = b"\x00\x02\x00\xfe" * (RATE // 200)  # above the gate, 18 dB below HEAD


@pytest.mark.parametrize(
    ("pcm", "ends"),
    [
        (quiet(1000), []),
        (HEAD * 60 + HUM * 120, [1.35]),  # 750 ms steady noise escape
        (HEAD * 2100, [20.0]),  # maximum duration
    ],
    ids=["silence", "steady-hum", "duration-limit"],
)
def test_chinese_endpoint_stays_bounded(pcm, ends):
    vad = audio.voice.make_voice_vad(rate=RATE, stt_language="zh")
    step = len(HEAD)  # 10 ms
    events = [e for i in range(0, len(pcm), step) for e in vad.feed(pcm[i : i + step], emit_speech=False)]
    assert [e.t for e in events if e.kind == "end"] == ends
