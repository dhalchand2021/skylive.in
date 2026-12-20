"""Answering a confirmation by voice (safety/spoken.py, `run --voice`)."""

import asyncio
from types import SimpleNamespace

import pytest

from freefall.audio import VoicePipeline
from freefall.commands import parse_line
from freefall.safety.gate import Verdict
from freefall.safety.spoken import VoiceConfirm, parse_spoken_answer

RATE = 16_000
SPEECH = b"\x40\x1f" * (RATE * 300 // 1000)
SILENCE = b"\x00\x00" * RATE


@pytest.mark.parametrize(
    "text",
    [
        "yes",
        "Yes.",
        "yeah, go ahead",
        "OK please",
        "do it",
        "أيوه",
        "ايوة.",
        "آه",
        "نعم",
        "تمام",
        "ماشي يا باشا",
        "نفذ",
    ],
)
def test_plain_yes(text):
    assert parse_spoken_answer(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "no",
        "No!",
        "nope",
        "don't",
        "stop",
        "wait",
        "لا",
        "لأ",
        "لاء",
        "مش دلوقتي",
        "بلاش",
        "وقف",
        "يس لا",
        "yes no",
        "okay no",
    ],
)
def test_no_wins(text):
    assert parse_spoken_answer(text) is False


@pytest.mark.parametrize(
    "text",
    [
        "",
        "hmm",
        "open Chrome",
        "yes and then open the settings window please",  # too long to be a plain answer
        "افتح كروم",
        "ايه ده",  # Egyptian "what is this", not a yes
    ],
)
def test_neither(text):
    assert parse_spoken_answer(text) is None


class NoTerminal:
    def usable(self):
        return False

    def reset(self):
        pass

    def poll(self):
        return None

    def echo(self, s):
        pass


class Typed(NoTerminal):
    def __init__(self, line):
        self.line = line

    def usable(self):
        return True

    def poll(self):
        return self.line


CMD = parse_line("press return")
VERDICT = Verdict("confirm", 0.0, "the focused element is unknown")


def confirmer(**kw):
    lines = []
    kw.setdefault("terminal", NoTerminal())
    return VoiceConfirm(printer=lines.append, poll_s=0.01, **kw), lines


async def answer_with(vc, *speech, delay=0.05):
    async def speak():
        await asyncio.sleep(delay)
        return [vc.claim(text, started_at=vc.clock()) for text in speech]

    ok, claimed = await asyncio.gather(vc(CMD, VERDICT), speak())
    return ok, claimed


def test_spoken_yes_confirms():
    vc, lines = confirmer()
    ok, claimed = asyncio.run(answer_with(vc, "أيوه"))
    assert ok is True and claimed == [True]
    assert any("-> yes" in line for line in lines)


def test_spoken_no_denies():
    vc, _ = confirmer()
    ok, claimed = asyncio.run(answer_with(vc, "no thanks"))
    assert ok is False and claimed == [True]


def test_unclear_speech_keeps_waiting_for_an_answer():
    vc, lines = confirmer()
    ok, claimed = asyncio.run(answer_with(vc, "hmm let me think about it", "yes"))
    assert ok is True and claimed == [True, True]
    assert any("not a yes or a no" in line for line in lines)


def test_no_answer_is_no():
    vc, lines = confirmer(timeout_s=0.1)
    assert asyncio.run(vc(CMD, VERDICT)) is False
    assert any("not confirmed" in line for line in lines)


def test_typed_answer_still_works():
    vc, _ = confirmer(terminal=Typed("y\n"))
    assert asyncio.run(vc(CMD, VERDICT)) is True
    vc, _ = confirmer(terminal=Typed("\n"))
    assert asyncio.run(vc(CMD, VERDICT)) is False


def test_nothing_is_claimed_without_an_open_prompt():
    vc, _ = confirmer()
    assert vc.claim("yes", started_at=0.0) is False


def test_speech_that_began_before_the_prompt_is_not_an_answer():
    async def scenario():
        vc, _ = confirmer(timeout_s=0.3)
        before = vc.clock()
        await asyncio.sleep(0.01)

        async def speak():
            await asyncio.sleep(0.05)
            return vc.claim("yes", started_at=before)

        return await asyncio.gather(vc(CMD, VERDICT), speak())

    ok, claimed = asyncio.run(scenario())
    assert claimed is False  # left to the pipeline as ordinary speech
    assert ok is False  # and the prompt timed out as a no


class Transcript:
    name = "fixture"

    def __init__(self, text):
        self.text = text

    async def transcribe(self, pcm, rate):
        return self.text


class NeverAddressed:
    """A decider that would drop the speech as not addressed to Freefall."""

    def __init__(self):
        self.calls = 0

    async def decide(self, questions, text="", images=()):
        self.calls += 1
        raise AssertionError("a claimed answer must not reach the decider")


def test_pipeline_hands_finals_to_claim_before_the_decider():
    async def scenario():
        decider = NeverAddressed()
        finals, offered = [], []

        def claim(text, started_at):
            offered.append((text, started_at))
            return True

        async def chunks():
            yield SPEECH, RATE
            yield SILENCE, RATE

        pipe = VoicePipeline(Transcript("yes"), decider, partial_every_s=60, on_final=finals.append, claim=claim)
        events = await asyncio.wait_for(pipe.run(chunks()), 3)
        return decider, finals, offered, events

    decider, finals, offered, events = asyncio.run(scenario())
    assert decider.calls == 0 and finals == []
    assert [text for text, _ in offered] == ["yes"]
    assert offered[0][1] > float("-inf")  # the time the speech began
    assert [e.kind for e in events] == ["answer"]


def test_pipeline_keeps_speech_the_claim_declines():
    async def scenario():
        finals = []

        async def chunks():
            yield SPEECH, RATE
            yield SILENCE, RATE

        pipe = VoicePipeline(Transcript("open notepad"), None, on_final=finals.append, claim=lambda t, s: False)
        await asyncio.wait_for(pipe.run(chunks()), 3)
        return finals

    assert asyncio.run(scenario()) == ["open notepad"]


CHUNK = len(SPEECH[: RATE * 2 * 30 // 1000])  # 30 ms, as the microphone sends


@pytest.mark.parametrize("voiced_before, taken", [(0, True), (1, False), (2, False), (3, False)])
def test_speech_under_way_when_the_prompt_opens_is_not_an_answer(voiced_before, taken):
    """The VAD opens after 90 ms of voice; the speech began at its first chunk."""

    async def scenario():
        vc, _ = confirmer(timeout_s=1.0)
        finals, prompt = [], None

        async def chunks():
            nonlocal prompt
            for i in range(8):
                if i == voiced_before:
                    await asyncio.sleep(0.05)
                    prompt = asyncio.create_task(vc(CMD, VERDICT))
                    await asyncio.sleep(0.05)
                yield SPEECH[:CHUNK], RATE
            yield SILENCE, RATE

        pipe = VoicePipeline(Transcript("no"), None, partial_every_s=60, on_final=finals.append, claim=vc.claim)
        await asyncio.wait_for(pipe.run(chunks()), 3)
        still_open = vc.open
        prompt.cancel()
        await asyncio.gather(prompt, return_exceptions=True)
        return still_open, finals

    still_open, finals = asyncio.run(scenario())
    assert still_open is not taken
    assert finals == ([] if taken else ["no"])


class CertainDecider:
    """Judges everything a complete request; can open a prompt meanwhile."""

    def __init__(self, meanwhile=lambda: None):
        self.calls = 0
        self.meanwhile = meanwhile

    async def decide(self, questions, text="", images=()):
        self.calls += 1
        self.meanwhile()
        return [SimpleNamespace(probability=1.0) for _ in questions]


@pytest.mark.parametrize("when, calls, intents", [("never", 1, 1), ("before", 0, 0), ("while deciding", 1, 0)])
def test_partial_is_not_a_request_while_a_prompt_is_open(when, calls, intents):
    async def scenario():
        state = {"open": when == "before"}
        seen, answers = [], []
        decider = CertainDecider(lambda: state.update(open=when == "while deciding"))

        async def chunks():
            for _ in range(4):
                yield SPEECH, RATE
                await asyncio.sleep(0.02)
            yield SILENCE, RATE

        pipe = VoicePipeline(
            Transcript("yes please go ahead"),
            decider,
            partial_every_s=0,
            on_intent=seen.append,
            claim=lambda text, started_at: answers.append(text) or True,
            answering=lambda: state["open"],
        )
        await asyncio.wait_for(pipe.run(chunks()), 3)
        return decider.calls, len(seen), answers

    assert asyncio.run(scenario()) == (calls, intents, ["yes please go ahead"])
