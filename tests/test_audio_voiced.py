"""input.audio.voiced: the client's WebRTC VAD may confirm quiet speech.

The brain still never sends silent audio to a recognizer. Without a voiced
event the energy gate decides; with one, a recording the gate found too quiet
is transcribed instead of dropped.
"""

import asyncio
import json
from types import SimpleNamespace

from freefall.config import Config
from freefall.server.session import HEADER, Session


def fake_session(monkeypatch, transcribe, sent):
    async def send(raw):
        sent.append(json.loads(raw))

    monkeypatch.setattr("freefall.server.session.make_stt", lambda *_: SimpleNamespace(transcribe=transcribe))
    return Session(Config(provider="fake", decider="fake", stt="fake"), ws=SimpleNamespace(send=send))


def test_a_voiced_recording_is_transcribed_even_when_the_energy_gate_says_silence(monkeypatch):
    async def run():
        sent: list = []
        calls = []

        async def transcribe(pcm, rate):
            calls.append((len(pcm), rate))
            return "open the calendar"

        s = fake_session(monkeypatch, transcribe, sent)
        started = []

        async def start(text, user=False):
            started.append((text, user))

        s.start = start
        await s.listen(b"\x00\x00" * 24000, client_voiced=True)
        assert calls == [(48000, 24000)]  # zero energy: only the client's word got it here
        assert started == [("open the calendar", True)]

    asyncio.run(run())


def test_without_the_event_the_energy_gate_still_drops_silence(monkeypatch):
    async def run():
        sent: list = []
        calls = []

        async def transcribe(pcm, rate):
            calls.append(len(pcm))
            return "should not run"

        s = fake_session(monkeypatch, transcribe, sent)
        await s.listen(b"\x00\x00" * 24000, client_voiced=False)
        assert calls == []
        assert any(e["type"] == "error" and e["data"]["code"] == "audio" for e in sent)

    asyncio.run(run())


def test_the_event_sets_the_flag_and_rejects_a_non_boolean(monkeypatch):
    async def run():
        s = fake_session(monkeypatch, lambda *_: asyncio.sleep(0), [])
        await s.receive(json.dumps({"type": "input.audio.voiced", "data": {"voiced": True}}))
        assert s.client_voiced is True
        await s.receive(json.dumps({"type": "input.audio.voiced", "data": {"voiced": False}}))
        assert s.client_voiced is False
        try:
            await s.receive(json.dumps({"type": "input.audio.voiced", "data": {"voiced": "yes"}}))
        except ValueError:
            pass
        else:
            raise AssertionError("a non-boolean voiced flag must be rejected")

    asyncio.run(run())


def test_a_new_recording_starts_unvoiced(monkeypatch):
    async def run():
        sent: list = []
        calls = []

        async def transcribe(pcm, rate):
            calls.append(len(pcm))
            return "open the calendar"

        s = fake_session(monkeypatch, transcribe, sent)
        started = []

        async def start(text, user=False):
            started.append(text)

        s.start = start
        pcm = HEADER.pack(2, 0.6, 1) + b"\x00\x00" * 960
        # First recording: the client confirms speech, the energy gate would not.
        await s.receive(pcm)
        await s.receive(json.dumps({"type": "input.audio.voiced", "data": {"voiced": True}}))
        await s.receive(json.dumps({"type": "input.audio.end", "data": {}}))
        await asyncio.wait_for(s.transcription, 2)
        assert calls == [1920] and started == ["open the calendar"]
        # Second recording: only silence arrives. Its first PCM chunk resets
        # the previous recording's confirmation, so nothing is transcribed.
        await s.receive(pcm)
        await s.receive(json.dumps({"type": "input.audio.end", "data": {}}))
        await asyncio.wait_for(s.transcription, 2)
        assert calls == [1920]
        assert any(e["type"] == "error" and e["data"]["code"] == "audio" for e in sent)

    asyncio.run(run())
