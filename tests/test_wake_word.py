import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from freefall.audio import VoicePipeline
from freefall.audio.utterance import wake_command
from freefall.config import Config, ConfigError, load_config
from freefall.server.session import Session
from freefall.live.agent import LiveAgent, LiveMetrics
from freefall.live.base import LiveEvent
from freefall.live.gemini import GeminiLiveBackend
from freefall.providers.base import ProviderError


@pytest.mark.parametrize(
    "text,expected",
    [
        ("FREEFALL, open notes", "open notes"),
        ("hey fReEfAlL: Open Notes", "Open Notes"),
        ("Freefall", ""),
        ("open notes", None),
        ("freefalling open notes", None),
        ("my_freefall open notes", None),
    ],
)
def test_wake_command(text, expected):
    assert wake_command(text) == expected


def test_whisper_split_default_wake_word():
    assert wake_command("Free Fall, say hello and finish.") == "say hello and finish."
    assert wake_command("free\tfall open notes") == "open notes"
    assert wake_command("carefree fall open notes") is None
    assert wake_command("free falling open notes") is None
    assert wake_command("Orbit, read notes", "Orbit") == "read notes"
    assert wake_command("Or bit, read notes", "Orbit") is None


def test_custom_word_and_config_validation(monkeypatch, tmp_path):
    assert wake_command("Orbit, read notes", "Orbit") == "read notes"
    monkeypatch.setattr("freefall.config.CONFIG_PATHS", [tmp_path / "config.toml"])
    monkeypatch.setenv("FREEFALL_WAKE_WORD", "")
    with pytest.raises(ConfigError, match="wake_word"):
        load_config()


def test_partial_requires_wake_and_final_does_not_start_twice():
    async def scenario():
        intent = asyncio.Event()
        texts = iter(["Freefall open my notes", "Freefall open my notes now"])
        async def transcribe(pcm, rate):
            return next(texts)

        intents, finals = [], []
        def on_intent(text):
            intents.append(text)
            intent.set()

        async def chunks():
            yield b"\x40\x1f" * 1440, 16000
            yield b"\x40\x1f" * 1440, 16000
            await intent.wait()
            yield bytes(16000), 16000

        pipe = VoicePipeline(
            SimpleNamespace(transcribe=transcribe), None, partial_every_s=0,
            min_words_for_intent=1, on_intent=on_intent, on_final=finals.append,
        )
        await asyncio.wait_for(pipe.run(chunks()), 3)
        assert intents == ["open my notes"]
        assert finals == ["open my notes now"]
    asyncio.run(scenario())


def test_missing_wake_never_emits_partial_or_final():
    async def scenario():
        async def chunks():
            yield b"\x40\x1f" * 1440, 16000
            yield b"\x40\x1f" * 1440, 16000
            await asyncio.sleep(0)
            yield bytes(16000), 16000
        async def transcribe(pcm, rate):
            return "open my notes please"
        intents, finals = [], []
        pipe = VoicePipeline(SimpleNamespace(transcribe=transcribe), None, partial_every_s=0,
                             on_intent=intents.append, on_final=finals.append)
        events = await pipe.run(chunks())
        assert not intents and not finals
        assert events[-1].kind == "ignored"
    asyncio.run(scenario())


def test_push_to_talk_requires_wake_but_stop_still_works():
    async def scenario():
        session = Session(Config())
        session.start = AsyncMock()
        session.stop = AsyncMock()
        try:
            await session.heard("open notes")
            session.start.assert_not_awaited()
            await session.heard("Freefall, open notes")
            session.start.assert_awaited_once_with("open notes", user=True)
            await session.heard("stop")
            session.stop.assert_awaited_once()
        finally:
            session.tasks.close()
    asyncio.run(scenario())


def test_live_requires_final_wake_and_resets_after_turn():
    async def scenario():
        agent = LiveAgent.__new__(LiveAgent)
        agent.s = SimpleNamespace(cfg=Config(), clock=SimpleNamespace(now=lambda: 0), emit=AsyncMock())
        agent.trace, agent.tasks = [], set()
        agent._tool_tasks, agent._answered = {}, {}
        agent._cancelled_calls, agent._barged = set(), set()
        agent.user_text = agent.agent_text = ""
        agent.heard_stop = agent.duplex = agent.wake_received = False
        agent._reply, agent._tool = AsyncMock(), AsyncMock()
        await agent._on_event(LiveEvent("transcript_in", text="Freefall open"))
        await agent._on_event(LiveEvent("tool_call", call_id="1", name="act"))
        agent._reply.assert_awaited_once()
        agent._tool.assert_not_awaited()
        await agent._on_event(LiveEvent("transcript_in", text="Freefall open notes", final=True))
        await agent._on_event(LiveEvent("tool_call", call_id="2", name="act"))
        await asyncio.gather(*agent.tasks)
        agent._tool.assert_awaited_once()
        await agent._on_event(LiveEvent("turn_complete"))
        await agent._on_event(LiveEvent("tool_call", call_id="3", name="act"))
        assert agent._reply.await_count == 2
    asyncio.run(scenario())


class _StubGeminiSession:
    def __init__(self, msgs):
        self.msgs = list(msgs)

    async def recv_message(self):
        if not self.msgs:
            raise ProviderError("closed")
        return self.msgs.pop(0)


def _make_live_agent():
    agent = LiveAgent.__new__(LiveAgent)
    agent.s = SimpleNamespace(cfg=Config(), clock=SimpleNamespace(now=lambda: 0), emit=AsyncMock())
    agent.trace, agent.tasks = [], set()
    agent.metrics = LiveMetrics()
    agent._tool_tasks, agent._answered = {}, {}
    agent._cancelled_calls, agent._barged = set(), set()
    agent.user_text = agent.agent_text = ""
    agent.heard_stop = agent.duplex = agent.wake_received = False
    agent._reply, agent._tool = AsyncMock(), AsyncMock()
    return agent


def test_gemini_live_complete_transcript_in_one_event():
    async def scenario():
        b = GeminiLiveBackend(api_key="k")
        b.session = _StubGeminiSession([
            {"serverContent": {"inputTranscription": {"text": "Freefall open notes", "finished": True}}},
            {"toolCall": {"functionCalls": [{"id": "c1", "name": "act", "args": {"lines": ["press enter"]}}]}},
        ])
        agent = _make_live_agent()
        events = [ev async for ev in b.events()]
        transcripts = [ev for ev in events if ev.kind == "transcript_in"]
        assert len(transcripts) == 1
        assert transcripts[0].text == "Freefall open notes"
        assert transcripts[0].final is True

        for ev in events:
            await agent._on_event(ev)
        await asyncio.gather(*agent.tasks)
        agent._tool.assert_awaited_once()
        agent._reply.assert_not_awaited()
    asyncio.run(scenario())


def test_gemini_live_split_chunks_accumulate_for_wake_word():
    async def scenario():
        b = GeminiLiveBackend(api_key="k")
        b.session = _StubGeminiSession([
            {"serverContent": {"inputTranscription": {"text": "Free"}}},
            {"serverContent": {"inputTranscription": {"text": "fall, "}}},
            {"serverContent": {"inputTranscription": {"text": "open notes", "finished": True}}},
            {"toolCall": {"functionCalls": [{"id": "c1", "name": "act", "args": {}}]}},
        ])
        agent = _make_live_agent()
        events = [ev async for ev in b.events()]
        transcripts = [(ev.text, ev.final) for ev in events if ev.kind == "transcript_in"]
        assert transcripts == [
            ("Free", False),
            ("fall, ", False),
            ("Freefall, open notes", True),
        ]

        for ev in events:
            await agent._on_event(ev)
        await asyncio.gather(*agent.tasks)
        assert agent.user_text == "Freefall, open notes"
        agent._tool.assert_awaited_once()
        agent._reply.assert_not_awaited()
    asyncio.run(scenario())


def test_gemini_live_empty_text_final_event_emits_accumulated_transcript():
    async def scenario():
        b = GeminiLiveBackend(api_key="k")
        b.session = _StubGeminiSession([
            {"serverContent": {"inputTranscription": {"text": "Freefall "}}},
            {"serverContent": {"inputTranscription": {"text": "open notes"}}},
            {"serverContent": {"inputTranscription": {"text": "", "finished": True}}},
            {"toolCall": {"functionCalls": [{"id": "c1", "name": "act", "args": {}}]}},
        ])
        agent = _make_live_agent()
        events = [ev async for ev in b.events()]
        transcripts = [(ev.text, ev.final) for ev in events if ev.kind == "transcript_in"]
        assert transcripts == [
            ("Freefall ", False),
            ("open notes", False),
            ("Freefall open notes", True),
        ]

        for ev in events:
            await agent._on_event(ev)
        await asyncio.gather(*agent.tasks)
        assert agent.user_text == "Freefall open notes"
        agent._tool.assert_awaited_once()
    asyncio.run(scenario())


def test_gemini_live_missing_wake_word_rejects_tool_call():
    async def scenario():
        b = GeminiLiveBackend(api_key="k")
        b.session = _StubGeminiSession([
            {"serverContent": {"inputTranscription": {"text": "open "}}},
            {"serverContent": {"inputTranscription": {"text": "notes"}}},
            {"serverContent": {"inputTranscription": {"text": "", "finished": True}}},
            {"toolCall": {"functionCalls": [{"id": "c1", "name": "act", "args": {}}]}},
        ])
        agent = _make_live_agent()
        for ev in [ev async for ev in b.events()]:
            await agent._on_event(ev)
        await asyncio.gather(*agent.tasks)
        assert agent.wake_received is False
        agent._tool.assert_not_awaited()
        agent._reply.assert_awaited_once()
    asyncio.run(scenario())


def test_gemini_live_resets_buffer_on_turn_complete_and_activity_start():
    async def scenario():
        b = GeminiLiveBackend(api_key="k")
        b.session = _StubGeminiSession([
            # Turn 1: partial wake word cut off by turnComplete
            {"serverContent": {"inputTranscription": {"text": "Freefall "}}},
            {"serverContent": {"turnComplete": True}},
            # Turn 2: no wake word; must not inherit "Freefall " from Turn 1
            {"serverContent": {"inputTranscription": {"text": "open notes", "finished": True}}},
            {"toolCall": {"functionCalls": [{"id": "c1", "name": "act", "args": {}}]}},
            # Turn 3: partial wake word cut off by ACTIVITY_START
            {"serverContent": {"inputTranscription": {"text": "Freefall "}}},
            {"voiceActivity": {"type": "ACTIVITY_START"}},
            {"serverContent": {"inputTranscription": {"text": "close notes", "finished": True}}},
            {"toolCall": {"functionCalls": [{"id": "c2", "name": "act", "args": {}}]}},
        ])
        agent = _make_live_agent()
        events = [ev async for ev in b.events()]
        finals = [ev.text for ev in events if ev.kind == "transcript_in" and ev.final]
        assert finals == ["open notes", "close notes"]

        for ev in events:
            await agent._on_event(ev)
        await asyncio.gather(*agent.tasks)
        agent._tool.assert_not_awaited()
        assert agent._reply.await_count == 2
    asyncio.run(scenario())
