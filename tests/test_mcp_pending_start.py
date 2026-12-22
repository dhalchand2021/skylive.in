"""An SDK caller can cancel while an earlier task is sending its last label."""

import asyncio
import json
import sys
from contextlib import AsyncExitStack
from pathlib import Path

import pytest
from mcp import types
from mcp.shared.exceptions import McpError
from mcp.shared.memory import create_connected_server_and_client_session as sdk_client

from freefall import mcp, server
from freefall.providers.fake import FakeProvider
from test_routines import app
from ws_test_server import socket_dir


async def tool(client, name, **args):
    result = await client.call_tool("freefall_" + name, args)
    assert not result.isError, result.content
    if name == "tasks":
        return result.structuredContent["result"]
    return json.loads(result.content[0].text)


async def interrupted_start(tmp_path, monkeypatch, *, two_callers):
    async with asyncio.timeout(10), app(tmp_path, monkeypatch, enabled=False) as client, AsyncExitStack() as stack:
        client.approve = False
        session = client.session
        planner = FakeProvider(script=['say "Which panel?"\n', 'done "ok"\n'])
        monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)
        monkeypatch.setattr(mcp, "load_config", lambda: pytest.fail("unexpected local fallback"))
        hub = server.Hub(session.cfg)
        hub.sessions.add(session)

        # Hold only the previous job's last send. Status lookups must still work.
        draining, release = asyncio.Event(), asyncio.Event()
        send = client.send

        async def pause(message):
            await send(message)
            if json.loads(message)["data"].get("label") == "Listening":
                draining.set()
                await release.wait()

        client.send = pause
        readers = {}
        control = hub.control

        async def handle(reader, writer, **kw):
            readers[asyncio.current_task()] = reader
            try:
                await control(reader, writer, **kw)
            except ConnectionError:
                if not reader.at_eof():
                    raise

        hub.control = handle
        path = Path(stack.enter_context(socket_dir())) / "control"
        monkeypatch.setattr(mcp, "socket_path", lambda _: path)
        if sys.platform == "win32":
            listener = await server._start_windows_control(hub, path)
        else:
            listener = await asyncio.start_unix_server(hub.control, str(path))
        await stack.enter_async_context(listener)

        class Caller(mcp.Bridge):
            async def call(self, op, **args):
                self.request_id = endpoint.get_context().request_context.request_id
                return await super().call(op, **args)

        bridge = Caller()
        endpoint = mcp.build(bridge)
        leaving = await stack.enter_async_context(sdk_client(endpoint))
        staying = await stack.enter_async_context(sdk_client(mcp.build()))
        try:
            first = await tool(staying, "run_task", text="Describe a panel")
            await draining.wait()
            previous = session.job
            old = await tool(staying, "task_status", id=first["task_id"])
            assert old["outcome"] == "needs_input"

            entered = asyncio.Queue()
            start = session.start

            async def track(*args, **kwargs):
                returned = asyncio.Event()
                entered.put_nowait((asyncio.current_task(), returned))
                try:
                    return await start(*args, **kwargs)
                finally:
                    returned.set()

            session.start = track
            pending = asyncio.create_task(tool(leaving, "run_task", text="Cancelled choice"))
            handler, returned = await entered.get()
            if returned.is_set():
                await pending  # surface an immediate busy response instead of cancelling a finished RPC
                pytest.fail("the second request did not wait")
            reader = readers[handler]
            if two_callers:
                other = asyncio.create_task(tool(staying, "run_task", text="Remaining choice"))
                await entered.get()
            # Observe EOF without reading any bytes that belong to Hub.control.
            disconnected = asyncio.Event()
            eof = reader.feed_eof

            def closed():
                eof()
                disconnected.set()

            reader.feed_eof = closed
            params = types.CancelledNotificationParams(requestId=bridge.request_id)
            await leaving.send_notification(types.ClientNotification(types.CancelledNotification(params=params)))
            with pytest.raises(McpError, match="Request cancelled"):
                await pending
            await disconnected.wait()
            assert session.job is previous and not previous.done()
            assert await session.call("tasks") == [old]
        finally:
            release.set()
        await handler
        accepted = await other if two_callers else None
        await session.job
        assert await tool(staying, "task_status", id=first["task_id"]) == old
        tasks = await tool(staying, "tasks")
        assert not session.acted and len(planner.calls) == len(tasks)
        return accepted, [t for t in tasks if t["task_id"] != first["task_id"]]


def test_cancelled_sdk_start_creates_no_task(tmp_path, monkeypatch):
    _, new = asyncio.run(interrupted_start(tmp_path, monkeypatch, two_callers=False))
    assert new == []


def test_remaining_sdk_caller_gets_the_only_new_id(tmp_path, monkeypatch):
    accepted, new = asyncio.run(interrupted_start(tmp_path, monkeypatch, two_callers=True))
    (task,) = new
    assert task["task_id"] == accepted["task_id"]
    assert task["title"] == accepted["title"] == "Remaining choice"
    assert task["outcome"] == "completed"
