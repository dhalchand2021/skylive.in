"""Offline Realtime turn tests with a simulated mic, server and speaker clock."""

import asyncio
import base64
import json
from unittest.mock import AsyncMock, Mock

import pytest

from freefall.live.openai import OpenAIRealtimeBackend

MIC = b"\x00\x10\x00\xe0" * 480  # 40 ms
REPLY = b"\x00\x08" * 24000  # one second


class Conversation:
    def __init__(self, monkeypatch):
        self.now = 10.0
        monkeypatch.setattr("freefall.live.openai.time", Mock(monotonic=lambda: self.now))
        self.backend = OpenAIRealtimeBackend(api_key="offline", speak=True)
        self.socket = AsyncMock()
        self.backend._ws = self.socket
        self.events = self.backend.events()

    def sent(self, kind):
        messages = [json.loads(c.args[0]) for c in self.socket.send.await_args_list]
        return [m for m in messages if m["type"] == kind]

    @property
    def replies(self):
        return len(self.sent("response.create"))

    async def receive(self, *messages):
        # A transcript marks the end of the batch, including events that yield nothing.
        self.socket.recv.side_effect = iter(
            [json.dumps(m) for m in messages]
            + [json.dumps({"type": "response.output_audio_transcript.delta", "delta": "end of batch"})]
        )
        out = []
        async for event in self.events:
            if event.text == "end of batch":
                break
            out.append(event)
        return out

    async def speak(self, item):
        await self.backend.send_audio(MIC, 24000)
        await self.receive(
            *(
                {"type": "input_audio_buffer." + stage, "item_id": item}
                for stage in ("speech_started", "speech_stopped", "committed")
            )
        )

    async def play(self):
        audio = base64.b64encode(REPLY).decode()
        out = await self.receive({"type": "response.output_audio.delta", "delta": audio})
        assert [e.audio for e in out] == [REPLY]

    async def done(self, status="completed"):
        return await self.receive({"type": "response.done", "response": {"status": status}})


def test_one_greeting_one_reply_even_with_distorted_feedback(monkeypatch):
    async def run():
        c = Conversation(monkeypatch)
        vad = c.backend.session_update("fixture", [])["session"]["audio"]["input"]["turn_detection"]
        assert not vad["create_response"] and not vad["interrupt_response"]
        await c.speak("hi")
        assert c.replies == 1
        await c.speak("late")
        await c.play()
        # A gap between output packets must not reopen the mic mid-sentence.
        c.now += 2
        await c.speak("during")
        await c.play()
        await c.play()
        await c.done()
        # Generation finished, but two seconds of audio are still queued.
        for _ in range(55):
            c.now += 0.04
            await c.speak("feedback")
        assert c.replies == 1
        assert [base64.b64decode(m["audio"]) for m in c.sent("input_audio_buffer.append")] == [MIC]
        c.now += 0.6
        await c.receive({"type": "input_audio_buffer.committed", "item_id": "hi"})
        assert c.replies == 1
        await c.speak("new")
        assert c.replies == 2
        assert len(c.sent("input_audio_buffer.append")) == 2
        await c.events.aclose()

    asyncio.run(run())


def test_silence_replayed_events_and_mismatched_commits_do_not_prompt(monkeypatch):
    async def run():
        c = Conversation(monkeypatch)
        await c.backend.send_audio(bytes(len(MIC)), 24000)
        await c.receive(
            {"type": "input_audio_buffer.speech_started", "item_id": "silent"},
            {"type": "input_audio_buffer.committed", "item_id": "silent"},
        )
        await c.backend.send_audio(MIC, 24000)
        await c.receive(
            {"type": "input_audio_buffer.speech_started", "item_id": "one"},
            {"type": "input_audio_buffer.committed", "item_id": "other"},
        )
        assert c.replies == 0
        await c.speak("real")
        await c.done()
        c.now += 1
        await c.speak("real")
        assert c.replies == 1
        await c.events.aclose()

    asyncio.run(run())


@pytest.mark.parametrize("early", [False, True])
def test_one_continuation_for_parallel_tools_and_none_after_speech(monkeypatch, early):
    async def run():
        c = Conversation(monkeypatch)

        async def call(cid):
            item = {"type": "function_call", "status": "completed", "call_id": cid, "name": "find"}
            await c.receive({"type": "response.output_item.done", "item": item})

        async def finish(cid):
            await c.backend.send_tool_result(cid, "find", {"ok": True})

        await c.speak("question")
        await call("a")
        await call("b")
        await finish("a")
        if early:
            await finish("b")
        assert c.replies == 1
        await c.done()
        if not early:
            assert c.replies == 1
            await finish("b")
        assert c.replies == 2
        await finish("b")
        await c.play()
        await call("c")
        await c.done()
        await finish("c")
        assert c.replies == 2
        await c.events.aclose()

    asyncio.run(run())


def test_cancel_discards_unplayed_time_and_allows_next_question(monkeypatch):
    async def run():
        c = Conversation(monkeypatch)
        await c.speak("question")
        await c.play()
        await c.play()
        events = await c.done("cancelled")
        assert events[0].kind == "interrupted"
        await c.speak("tail")
        assert c.replies == 1
        c.now += 1
        await c.speak("next")
        assert c.replies == 2
        await c.events.aclose()

    asyncio.run(run())


def test_rejected_or_automatic_voice_turns_stop_live(monkeypatch):
    async def run():
        for event in [
            {"type": "session.updated", "session": {"audio": {"input": {"turn_detection": {"create_response": True}}}}},
            {"type": "error", "error": {"event_id": "freefall_voice_setup"}},
            {"type": "error", "error": {"event_id": "freefall_voice_turn_1"}},
            {"type": "response.created"},
        ]:
            c = Conversation(monkeypatch)
            assert [e.kind for e in await c.receive(event)] == ["error", "closed"]
            assert c.replies == 0

    asyncio.run(run())


def test_whole_session_drops_repeated_mic_input_while_sending_the_complete_reply(monkeypatch):
    from freefall.config import Config
    from freefall.server.session import HEADER, Session

    async def run():
        now = Mock(return_value=100.0)
        monkeypatch.setattr("freefall.live.openai.time", Mock(monotonic=now))
        monkeypatch.setenv("OPENAI_API_KEY", "offline")
        config = Config(provider="fake:scripted", decider="local", grounder="", live_provider="openai-realtime:fixture")
        client, socket = AsyncMock(), AsyncMock()
        messages = asyncio.Queue()
        incoming = asyncio.Queue()
        socket.recv.side_effect = incoming.get
        socket.send.side_effect = lambda raw: messages.put_nowait(json.loads(raw))
        connection = AsyncMock()
        connection.__aenter__.return_value = socket
        monkeypatch.setattr("freefall.live.openai.connect", Mock(return_value=connection))
        session = Session(config, ws=client)
        finished = asyncio.Event()
        played = []

        def observe(raw):
            if isinstance(raw, bytes):
                played.append(raw[HEADER.size :])
            elif json.loads(raw)["type"] == "live.transcript" and json.loads(raw)["data"]["final"]:
                finished.set()

        client.send.side_effect = observe

        def emit(kind, **fields):
            incoming.put_nowait(json.dumps(dict(type=kind, **fields)))

        async def ask(seq):
            session.media(HEADER.pack(2, 1.0, seq) + MIC)
            assert (await messages.get())["type"] == "input_audio_buffer.append"
            for step in ("speech_started", "speech_stopped", "committed"):
                emit("input_audio_buffer." + step, item_id=str(seq))
            assert (await messages.get())["type"] == "response.create"

        try:
            async with asyncio.timeout(3):
                await session.live_start(speak=True)
                update = await messages.get()
                emit("session.updated", session=update["session"])
                await ask(1)
                emit("response.created")
                emit("response.output_audio_transcript.delta", delta="Yes, I can hear you.")
                for packet in (REPLY, MIC, REPLY):
                    emit("response.output_audio.delta", delta=base64.b64encode(packet).decode())
                emit("response.done", response={"status": "completed"})
                await finished.wait()
                assert played == [REPLY, MIC, REPLY]
                for i in range(60):
                    now.return_value += 0.04
                    session.media(HEADER.pack(2, 1.0, i + 2) + MIC)
                assert session.live.audio_q.empty()
                assert messages.empty()
                now.return_value += 0.5
                await ask(62)
                await session.receive(json.dumps({"type": "computer.input.nack", "data": {"scope": "escape"}}))
                assert session.live is None
                assert messages.empty()
        finally:
            await session.close()

    asyncio.run(run())
