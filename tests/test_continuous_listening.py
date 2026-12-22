import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from freefall.config import Config
from freefall.server.session import HEADER, Session


async def submit(session, seq):
    await session.receive(HEADER.pack(2, 0, seq) + b"\x00\x20" * seq * 80)
    data = {"clip_id": str(seq), "pointer": {"x": seq, "y": 2}}
    await session.receive(json.dumps({"type": "input.audio.end", "data": data}))


def test_followups_wait_for_recognition_and_execution_with_their_own_pointer():
    async def run():
        session = Session(Config(stt="fake"))
        gate = asyncio.Event()
        processing = asyncio.Event()
        calls = []

        async def transcribe(pcm):
            processing.set()
            await gate.wait()
            return f"request {len(pcm)}"

        async def start(text, user):
            session.idle()
            calls.append((text, session.request_pointer["x"], user))
            session.job = asyncio.create_task(asyncio.sleep(0))

        session.transcribe = transcribe
        session.start = start
        active = asyncio.Event()
        session.job = asyncio.create_task(active.wait())
        try:
            await submit(session, 1)
            await processing.wait()
            await submit(session, 2)
            gate.set()
            await session.transcription
            assert not calls and session.request_pointer is None
            active.set()
            await session.speech_dispatch
            assert calls == [("request 160", 1, True), ("request 320", 2, True)]
        finally:
            await session.close()

    asyncio.run(asyncio.wait_for(run(), 3))


def test_spoken_stop_cancels_active_and_queued_work():
    async def run():
        session = Session(Config(stt="fake"))
        session.transcribe = AsyncMock(side_effect=["next request", "stop", "never run"])
        session.start = AsyncMock()
        session.job = asyncio.create_task(asyncio.Event().wait())
        try:
            await submit(session, 1)
            await session.transcription
            await submit(session, 2)
            await submit(session, 3)
            await session.transcription
            assert session.job.cancelled()
            assert not session.spoken_requests and not session.recordings
            session.start.assert_not_called()
        finally:
            await session.close()

    asyncio.run(asyncio.wait_for(run(), 3))


def test_two_clips_over_websocket_while_first_command_waits(monkeypatch):
    from test_server import FakeProvider, ack, client, send, until

    class Planner(FakeProvider):
        async def stream(self, *args, **kwargs):
            yield 'done "ok"'

    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: Planner())

    async def run():
        async with client() as (ws, session):
            session.transcribe = AsyncMock(side_effect=["first request", "second request"])
            await ws.send(HEADER.pack(2, 0, 1) + b"\x00\x20" * 960)
            await send(ws, "input.audio.end", clip_id="first")
            await until(ws, "task.updated", title="first request")
            command = (await until(ws, "computer.commands"))["cmds"][0]
            await ws.send(HEADER.pack(2, 0, 2) + b"\x00\x20" * 960)
            await send(ws, "input.audio.end", clip_id="second")
            await ack(ws, command)
            await until(ws, "task.updated", title="second request")
            await ack(ws, (await until(ws, "computer.commands"))["cmds"][0])
            await until(ws, "task.updated", title="second request", state="done")

    asyncio.run(run())


def test_invalid_clip_ids_never_queue_audio_or_fallback_text():
    async def run():
        session = Session(Config(stt="fake"))
        try:
            for invalid in (None, 1, "", "x" * 65):
                await session.receive(HEADER.pack(2, 0, 1) + b"\x00\x20" * 80)
                for event in ("input.audio.end", "input.text.append"):
                    data = {"clip_id": invalid, "spoken": True, "text": "next"}
                    with pytest.raises(ValueError, match="invalid clip id"):
                        await session.receive(json.dumps({"type": event, "data": data}))
                assert not session.audio and not session.recordings and not session.spoken_requests
        finally:
            await session.close()

    asyncio.run(run())


def test_busy_rejection_identifies_the_clip_to_discard():
    async def run():
        session = Session(Config(stt="fake"))
        session.emit = AsyncMock()
        session.transcription = asyncio.create_task(asyncio.Event().wait())
        try:
            for seq in range(2, 7):
                await submit(session, seq)
            session.emit.assert_awaited_with(
                "error", code="audio_busy", message="Still transcribing, try again", clip_id="6"
            )
            assert [item[2] for item in session.recordings] == ["2", "3", "4", "5"]
        finally:
            await session.close()

    asyncio.run(run())
