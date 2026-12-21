import asyncio
import json
from unittest.mock import AsyncMock

from mcp.shared.memory import create_connected_server_and_client_session

from freefall.config import Config
from freefall.mcp import Bridge, build
from freefall.server.session import Session


def test_inbox_lists_only_attention_ids_and_no_private_text():
    async def run():
        session = Session(Config())
        try:
            for i in range(5):
                task = session.tasks.add(f"PRIVATE {i}")
                session.tasks.note("PRIVATE note", task.id)
                session.tasks.done(task.id)
                if i < 4:
                    session.asked.add(task.id)
                if i == 3:
                    session.stopped.add(task.id)
            session.tasks.add("PRIVATE active")
            session.tasks.add("PRIVATE queued")
            async with create_connected_server_and_client_session(build(session)) as client:
                result = await client.call_tool("freefall_inbox", {"limit": 2})
                assert not result.isError
                data = json.loads(result.content[0].text)
                assert data == {
                    "active": 1,
                    "queued": 1,
                    "completed": 1,
                    "stopped": 1,
                    "needs_input": 3,
                    "question_ids": [3, 2],
                    "has_more": True,
                }
                assert "PRIVATE" not in str(result)
                for limit in (0, 51):
                    assert (await client.call_tool("freefall_inbox", {"limit": limit})).isError
                session.asked.clear()
                again = await client.call_tool("freefall_inbox", {})
                assert json.loads(again.content[0].text)["question_ids"] == []
                assert session.capture is None
        finally:
            await session.close()

    asyncio.run(run())


def test_inbox_follows_local_work_without_connecting_to_a_different_session(monkeypatch):
    async def run():
        bridge = Bridge()
        bridge.local = Session(Config())
        try:
            question = bridge.local.tasks.add("question")
            bridge.local.tasks.done(question.id)
            bridge.local.asked.add(question.id)
            bridge.local.tasks.add("working")
            connect = AsyncMock(side_effect=AssertionError("must stay local"))
            monkeypatch.setattr(asyncio, "open_unix_connection", connect, raising=False)
            monkeypatch.setattr(bridge, "_open_windows", connect)
            async with create_connected_server_and_client_session(build(bridge)) as client:
                inbox = await client.call_tool("freefall_inbox", {"limit": 2})
                data = json.loads(inbox.content[0].text)
                assert data["active"] == 1
                assert data["question_ids"] == [question.id]
                status = await client.call_tool("freefall_task_status", {"id": data["question_ids"][0]})
                assert not status.isError
                assert json.loads(status.content[0].text)["outcome"] == "needs_input"
                connect.assert_not_awaited()
                connect.side_effect = ValueError("app lookup")
                unknown = await client.call_tool("freefall_task_status", {"id": question.id + 100})
                assert unknown.isError
                assert "app lookup" in unknown.content[0].text
                connect.assert_awaited_once()
        finally:
            await bridge.close()

    asyncio.run(run())
