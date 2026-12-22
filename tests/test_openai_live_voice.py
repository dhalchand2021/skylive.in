"""Check the OpenAI session created by a real live.start message, offline."""

import asyncio
import json
from unittest.mock import AsyncMock, Mock

import pytest

from freefall.config import Config
from freefall.live.openai import OpenAIRealtimeBackend
from freefall.server.session import Session


@pytest.mark.parametrize(("data", "mode"), [({}, "text"), ({"speak": True}, "audio"), ({"speak": "yes"}, "text")])
def test_openai_live_reply_mode(monkeypatch, data, mode):
    monkeypatch.setenv("OPENAI_API_KEY", "offline")
    socket = AsyncMock()
    socket.recv.side_effect = asyncio.Event().wait
    connection = AsyncMock()
    connection.__aenter__.return_value = socket
    monkeypatch.setattr("freefall.live.openai.connect", Mock(return_value=connection))

    async def run():
        cfg = Config(
            provider="fake:scripted", decider="local", grounder="", live_provider="openai-realtime:gpt-realtime-2.1"
        )
        session = Session(cfg, ws=AsyncMock())
        try:
            await session.receive(json.dumps({"type": "live.start", "data": data}))
            update = json.loads(socket.send.await_args_list[0].args[0])
            assert update["type"] == "session.update"
            assert update["session"]["output_modalities"] == [mode]
            vad = update["session"]["audio"]["input"]["turn_detection"]
            assert vad["create_response"] is (mode == "text")
            assert vad["interrupt_response"] is (mode == "text")
        finally:
            await session.close()

    asyncio.run(run())


@pytest.mark.parametrize("speak", [False, True])
def test_qwen_uses_the_same_voice_opt_in(monkeypatch, speak):
    from freefall.live import make_backend

    monkeypatch.setenv("DASHSCOPE_API_KEY", "offline")
    backend = make_backend("qwen:fixture", Config(), speak=speak)
    assert ("audio" in backend.session_update("fixture", [])["session"]["modalities"]) == speak


def test_escape_cancels_pending_tool_without_prompting_another_reply(monkeypatch):
    from freefall.live.base import LiveEvent

    async def run():
        cfg = Config(
            provider="fake:scripted", decider="local", grounder="", live_provider="openai-realtime:gpt-realtime-2.1"
        )
        session = Session(cfg, ws=AsyncMock())
        socket = AsyncMock()
        socket.recv.side_effect = asyncio.Event().wait
        connection = AsyncMock()
        connection.__aenter__.return_value = socket
        monkeypatch.setattr("freefall.live.openai.connect", Mock(return_value=connection))
        monkeypatch.setenv("OPENAI_API_KEY", "offline")
        started = asyncio.Event()

        async def pending(**kwargs):
            started.set()
            await asyncio.Event().wait()

        try:
            await session.live_start(speak=True)
            agent = session.live
            assert isinstance(agent.backend, OpenAIRealtimeBackend)
            agent.tool_act = pending
            await agent._on_event(LiveEvent("tool_call", call_id="a1", name="act"))
            await asyncio.wait_for(started.wait(), 2)
            await session.receive(json.dumps({"type": "computer.input.nack", "data": {"scope": "escape"}}))
            messages = [json.loads(c.args[0]) for c in socket.send.await_args_list]
            assert session.live is None
            assert [m["type"] for m in messages] == ["session.update", "conversation.item.create"]
            assert json.loads(messages[-1]["item"]["output"])["ok"] is False
        finally:
            await session.close()

    asyncio.run(run())
