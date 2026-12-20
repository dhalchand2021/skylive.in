"""A brain control connection that accepts but never answers must not hang an
MCP query forever (#837). Queries get one deadline over drain + read; the
acting operations keep their own waits."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

from freefall import mcp

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="posix control channel")


async def _with_server(handler, fn):
    """Run `fn(bridge)` against a control socket served by `handler`."""
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "control.sock"
        live: set[asyncio.Task] = set()

        async def run_handler(reader, writer):
            task = asyncio.current_task()
            if task is not None:
                live.add(task)
            try:
                await handler(reader, writer)
            finally:
                writer.close()
                if task is not None:
                    live.discard(task)

        server = await asyncio.start_unix_server(run_handler, str(path))
        real = mcp.socket_path
        mcp.socket_path = lambda _port: path
        try:
            bridge = mcp.Bridge()
            return await fn(bridge)
        finally:
            mcp.socket_path = real
            for task in list(live):
                task.cancel()
            if live:
                await asyncio.gather(*live, return_exceptions=True)
            server.close()
            await server.wait_closed()
            await bridge.close()


async def _read_request(reader):
    return json.loads(await reader.readline())


def test_query_times_out_when_the_brain_never_answers(monkeypatch):
    monkeypatch.setattr(mcp, "QUERY_DEADLINE", 0.1)

    async def silent(reader, writer):
        await _read_request(reader)  # take the request, send nothing back
        await asyncio.sleep(5)  # stay open and silent: no EOF, no answer

    async def run(bridge):
        with pytest.raises(ValueError, match="Brain control query timed out"):
            await bridge.call("tasks")
        # The request may have reached the brain: no silent local fallback.
        assert bridge.local is None

    asyncio.run(_with_server(silent, run))


def test_query_times_out_when_the_drain_stalls(monkeypatch):
    monkeypatch.setattr(mcp, "QUERY_DEADLINE", 0.1)

    async def never_read(reader, writer):
        await asyncio.sleep(1.0)  # never read: the client's drain fills up

    async def run(bridge):
        # A payload larger than the socket buffer makes drain block for real.
        with pytest.raises(ValueError, match="Brain control query timed out"):
            await bridge.call("observe", blob="x" * (1 << 21))
        assert bridge.local is None

    asyncio.run(_with_server(never_read, run))


def test_query_still_returns_a_normal_reply():
    async def answer(reader, writer):
        request = await _read_request(reader)
        writer.write(json.dumps({"value": ["ok:" + request["op"]]}).encode() + b"\n")
        await writer.drain()

    async def run(bridge):
        assert await bridge.call("tasks") == ["ok:tasks"]
        assert bridge.local is None  # the connected brain answered

    asyncio.run(_with_server(answer, run))


def test_external_cancellation_is_not_reported_as_a_timeout(monkeypatch):
    monkeypatch.setattr(mcp, "QUERY_DEADLINE", 30.0)

    async def silent(reader, writer):
        await _read_request(reader)
        await asyncio.sleep(5)

    async def run(bridge):
        task = asyncio.create_task(bridge.call("observe"))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert bridge.local is None

    asyncio.run(_with_server(silent, run))


def test_acting_operations_get_no_query_deadline(monkeypatch):
    monkeypatch.setattr(mcp, "QUERY_DEADLINE", 0.1)

    async def silent(reader, writer):
        await _read_request(reader)
        await asyncio.sleep(5)

    async def run(bridge):
        # act waits out a confirmation itself: the query budget must not cut it.
        task = asyncio.create_task(bridge.call("act", line="wait 1"))
        await asyncio.sleep(0.3)  # several query deadlines later
        assert not task.done()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert bridge.local is None

    asyncio.run(_with_server(silent, run))
