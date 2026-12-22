"""Windows control channel: loopback TCP port + per-run token.

The token server and the endpoint reader are plain asyncio TCP, so they are
tested on every platform; the end-to-end serve test runs only on Windows.
"""

from __future__ import annotations

import asyncio
import json
import sys
from contextlib import ExitStack, asynccontextmanager
from unittest.mock import AsyncMock, Mock

import pytest

from freefall import server
from freefall.config import Config
from freefall.mcp import Bridge


async def ask(port, payload):
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        writer.write((json.dumps(payload) + "\n").encode())
        await writer.drain()
        return json.loads(await reader.readline())
    finally:
        writer.close()


def test_control_port_needs_the_run_token_and_removes_its_endpoint(tmp_path):
    async def run():
        path = tmp_path / "control-1.json"
        control = await server._start_windows_control(server.Hub(Config()), path)
        async with control:
            endpoint = json.loads(path.read_text(encoding="utf-8"))
            assert set(endpoint) == {"port", "token"} and len(endpoint["token"]) == 64
            port = endpoint["port"]
            assert await ask(port, {"op": "tasks"}) == {"error": "unauthorized"}
            assert await ask(port, {"op": "tasks", "token": "wrong"}) == {"error": "unauthorized"}
            assert await ask(port, {"op": "tasks", "token": endpoint["token"]}) == {"offline": True}
        assert not path.exists()

    asyncio.run(run())


def test_locked_endpoint_still_closes_the_listener():
    listener = Mock(wait_closed=AsyncMock())
    path = Mock(unlink=Mock(side_effect=PermissionError("endpoint in use")))

    async def run():
        async with server._WindowsControl(listener, path):
            pass

    with pytest.raises(PermissionError, match="endpoint in use"):
        asyncio.run(run())
    listener.close.assert_called_once_with()
    listener.wait_closed.assert_awaited_once_with()


def test_locked_temporary_file_still_closes_the_listener_on_startup_failure(tmp_path, monkeypatch):
    listener = Mock(sockets=[Mock(getsockname=lambda: ("127.0.0.1", 12345))], wait_closed=AsyncMock())
    monkeypatch.setattr(asyncio, "start_server", AsyncMock(return_value=listener))
    monkeypatch.setattr(server.os, "replace", Mock(side_effect=PermissionError("cannot publish")))
    monkeypatch.setattr(server.Path, "unlink", Mock(side_effect=PermissionError("temporary file in use")))

    with pytest.raises(PermissionError, match="temporary file in use"):
        asyncio.run(server._start_windows_control(server.Hub(Config()), tmp_path / "control.json"))
    listener.close.assert_called_once_with()
    listener.wait_closed.assert_awaited_once_with()


@pytest.mark.skipif(sys.platform != "win32", reason="An open reader prevents replacement and unlink on Windows")
def test_locked_temp_file_does_not_leave_a_live_windows_listener(tmp_path, monkeypatch):
    endpoint = tmp_path / "control.json"
    endpoint.write_bytes(b"previous endpoint")
    start_server = asyncio.start_server
    replace = server.os.replace
    listener = None

    async def capture_listener(*args, **kwargs):
        nonlocal listener
        listener = await start_server(*args, **kwargs)
        return listener

    with ExitStack() as readers:

        def publish(source, destination):
            if destination == endpoint:
                readers.enter_context(source.open("rb"))
            replace(source, destination)

        async def run():
            monkeypatch.setattr(asyncio, "start_server", capture_listener)
            monkeypatch.setattr(server.os, "replace", publish)
            try:
                with pytest.raises(PermissionError) as error:
                    await server._start_windows_control(server.Hub(Config()), endpoint)
                assert error.value.winerror == 32
                assert endpoint.read_bytes() == b"previous endpoint"
                assert listener is not None and not listener.is_serving()
            finally:
                if listener is not None:
                    listener.close()
                    await listener.wait_closed()

        asyncio.run(run())


@pytest.mark.skipif(sys.platform != "win32", reason="Windows readers block endpoint removal")
def test_locked_published_endpoint_stops_the_real_listener(tmp_path):
    async def run():
        path = tmp_path / "control.json"
        control = await server._start_windows_control(server.Hub(Config()), path)
        listener = control.server
        try:
            assert listener.is_serving()
            with path.open("rb"), pytest.raises(PermissionError) as error:
                async with control:
                    pass
            assert error.value.winerror == 32
            assert not listener.is_serving()
        finally:
            listener.close()
            await listener.wait_closed()

    asyncio.run(run())


def test_bridge_reads_the_endpoint_or_falls_back(tmp_path):
    async def run():
        async def handler(reader, writer):
            writer.close()

        listener = await asyncio.start_server(handler, "127.0.0.1", 0)
        port = listener.sockets[0].getsockname()[1]
        good = tmp_path / "good.json"
        good.write_text(json.dumps({"port": port, "token": "tok-123"}), encoding="utf-8")
        reader, writer, token = await Bridge._open_windows(good)
        assert token == "tok-123"
        writer.close()
        for bad in ({"port": port}, {"port": "x", "token": "t"}, {"port": port, "token": 5}, []):
            (tmp_path / "bad.json").write_text(json.dumps(bad), encoding="utf-8")
            assert await Bridge._open_windows(tmp_path / "bad.json") is None, bad
        assert await Bridge._open_windows(tmp_path / "missing.json") is None
        listener.close()
        await asyncio.wait_for(listener.wait_closed(), 5)

    asyncio.run(run())


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only end to end")
def test_windows_serve_and_bridge_end_to_end(monkeypatch, tmp_path):
    import freefall.mcp as mcp

    async def run():
        ready = asyncio.get_running_loop().create_future()

        real_listen = server.listen

        @asynccontextmanager
        async def capture_port(*args, **kwargs):
            async with real_listen(*args, **kwargs) as listener:
                ready.set_result(listener.sockets[0].getsockname()[1])
                yield listener

        control = tmp_path / "control.json"
        monkeypatch.setattr(server, "listen", capture_port)
        monkeypatch.setattr(server, "socket_path", lambda port: control)
        monkeypatch.setattr(mcp, "socket_path", lambda port: control)
        task = asyncio.create_task(server.serve("127.0.0.1", 0, Config()))
        try:
            await asyncio.wait_for(ready, 5)
            for _ in range(100):
                if control.exists():
                    break
                await asyncio.sleep(0.01)
            bridge = Bridge()
            # No app connected: the brain answers offline and the bridge uses
            # its local dry-run session.
            assert isinstance(await bridge.call("tasks"), list)
            await bridge.close()
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        assert not control.exists()

    asyncio.run(run())
