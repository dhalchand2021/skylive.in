"""Windows control channel: loopback TCP port + per-run token.

The token server and the endpoint reader are plain asyncio TCP, so they are
tested on every platform; the end-to-end serve test runs only on Windows.
"""

from __future__ import annotations

import asyncio
import json
import sys
import threading
from contextlib import asynccontextmanager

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


def test_control_port_closes_server_and_cleans_tmp_on_write_error(monkeypatch, tmp_path):
    def failing_replace(_src, _dst):
        raise OSError("disk full")

    monkeypatch.setattr(server.os, "replace", failing_replace)

    async def run():
        path = tmp_path / "control-1.json"
        previous = json.dumps({"port": 1, "token": "previous"})
        path.write_text(previous, encoding="utf-8")
        with pytest.raises(OSError, match="disk full"):
            await server._start_windows_control(server.Hub(Config()), path)
        assert path.read_text(encoding="utf-8") == previous
        assert [p.name for p in tmp_path.iterdir()] == [path.name]

    asyncio.run(run())


class FakeListener:
    def __init__(self, port: int = 12345):
        self.sockets = [type("Sock", (), {"getsockname": lambda _s: ("127.0.0.1", port)})()]
        self.closed = False
        self.waited = False

    def close(self):
        self.closed = True

    async def wait_closed(self):
        self.waited = True


def test_control_port_cancellation_before_replace_publishes_nothing(monkeypatch, tmp_path):
    entered = threading.Event()
    release = threading.Event()
    finished = threading.Event()
    listener = FakeListener()
    real_write = server._write_windows_endpoint
    real_dumps = server.json.dumps
    real_replace = server.os.replace
    replace_called = False

    async def fake_start_server(*_args, **_kwargs):
        return listener

    def paused_dumps(obj):
        entered.set()
        release.wait(timeout=5)
        return real_dumps(obj)

    def tracked_write(*args, **kwargs):
        try:
            return real_write(*args, **kwargs)
        finally:
            finished.set()

    def tracked_replace(src, dst):
        nonlocal replace_called
        replace_called = True
        return real_replace(src, dst)

    monkeypatch.setattr(server.asyncio, "start_server", fake_start_server)
    monkeypatch.setattr(server.json, "dumps", paused_dumps)
    monkeypatch.setattr(server, "_write_windows_endpoint", tracked_write)
    monkeypatch.setattr(server.os, "replace", tracked_replace)

    async def run():
        path = tmp_path / "control-1.json"
        task = asyncio.create_task(server._start_windows_control(server.Hub(Config()), path))
        assert await asyncio.to_thread(entered.wait, 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert listener.closed and listener.waited
        release.set()
        assert await asyncio.to_thread(finished.wait, 5)
        assert not replace_called
        assert not path.exists()
        assert not list(tmp_path.iterdir())

    asyncio.run(run())


def test_control_port_cancellation_inside_replace_removes_own_file(monkeypatch, tmp_path):
    entered = threading.Event()
    release = threading.Event()
    finished = threading.Event()
    listener = FakeListener()
    real_write = server._write_windows_endpoint
    real_replace = server.os.replace

    async def fake_start_server(*_args, **_kwargs):
        return listener

    def paused_replace(src, dst):
        entered.set()
        release.wait(timeout=5)
        return real_replace(src, dst)

    def tracked_write(*args, **kwargs):
        try:
            return real_write(*args, **kwargs)
        finally:
            finished.set()

    monkeypatch.setattr(server.asyncio, "start_server", fake_start_server)
    monkeypatch.setattr(server.os, "replace", paused_replace)
    monkeypatch.setattr(server, "_write_windows_endpoint", tracked_write)

    async def run():
        path = tmp_path / "control-1.json"
        task = asyncio.create_task(server._start_windows_control(server.Hub(Config()), path))
        assert await asyncio.to_thread(entered.wait, 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert listener.closed and listener.waited
        release.set()
        assert await asyncio.to_thread(finished.wait, 5)
        assert not path.exists()
        assert not list(tmp_path.iterdir())

    asyncio.run(run())


def test_control_port_cancellation_keeps_newer_listener_endpoint(monkeypatch, tmp_path):
    entered = threading.Event()
    release = threading.Event()
    finished = threading.Event()
    first = FakeListener(port=11111)
    second = FakeListener(port=22222)
    listeners = iter([first, second])
    real_write = server._write_windows_endpoint
    real_dumps = server.json.dumps
    first_paused = False

    async def fake_start_server(*_args, **_kwargs):
        return next(listeners)

    def paused_dumps(obj):
        nonlocal first_paused
        if not first_paused and obj.get("port") == 11111:
            first_paused = True
            entered.set()
            release.wait(timeout=5)
        return real_dumps(obj)

    def tracked_write(path, port, token, *args, **kwargs):
        try:
            return real_write(path, port, token, *args, **kwargs)
        finally:
            if port == 11111:
                finished.set()

    monkeypatch.setattr(server.asyncio, "start_server", fake_start_server)
    monkeypatch.setattr(server.json, "dumps", paused_dumps)
    monkeypatch.setattr(server, "_write_windows_endpoint", tracked_write)

    async def run():
        path = tmp_path / "control-1.json"
        task = asyncio.create_task(server._start_windows_control(server.Hub(Config()), path))
        assert await asyncio.to_thread(entered.wait, 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert first.closed and first.waited

        control = await server._start_windows_control(server.Hub(Config()), path)
        newer = path.read_text(encoding="utf-8")
        assert json.loads(newer)["port"] == 22222

        release.set()
        assert await asyncio.to_thread(finished.wait, 5)
        assert path.read_text(encoding="utf-8") == newer
        assert [p.name for p in tmp_path.iterdir()] == [path.name]
        async with control:
            pass
        assert not path.exists()

    asyncio.run(run())


def test_control_port_cancellation_inside_replace_serializes_newer_listener(monkeypatch, tmp_path):
    a_entered = threading.Event()
    a_release = threading.Event()
    a_finished = threading.Event()
    b_wrote = threading.Event()
    first = FakeListener(port=11111)
    second = FakeListener(port=22222)
    listeners = iter([first, second])
    real_write = server._write_windows_endpoint
    real_replace = server.os.replace
    real_dumps = server.json.dumps
    first_paused = False

    async def fake_start_server(*_args, **_kwargs):
        return next(listeners)

    def tracked_dumps(obj):
        if obj.get("port") == 22222:
            b_wrote.set()
        return real_dumps(obj)

    def paused_replace(src, dst):
        nonlocal first_paused
        if not first_paused:
            first_paused = True
            a_entered.set()
            a_release.wait(timeout=5)
        return real_replace(src, dst)

    def tracked_write(path, port, token, *args, **kwargs):
        try:
            return real_write(path, port, token, *args, **kwargs)
        finally:
            if port == 11111:
                a_finished.set()

    monkeypatch.setattr(server.asyncio, "start_server", fake_start_server)
    monkeypatch.setattr(server.json, "dumps", tracked_dumps)
    monkeypatch.setattr(server.os, "replace", paused_replace)
    monkeypatch.setattr(server, "_write_windows_endpoint", tracked_write)

    async def run():
        path = tmp_path / "control-1.json"
        task_a = asyncio.create_task(server._start_windows_control(server.Hub(Config()), path))
        assert await asyncio.to_thread(a_entered.wait, 5)
        task_a.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task_a
        assert first.closed and first.waited

        task_b = asyncio.create_task(server._start_windows_control(server.Hub(Config()), path))
        assert await asyncio.to_thread(b_wrote.wait, 5)
        await asyncio.sleep(0)
        assert not task_b.done()

        a_release.set()
        assert await asyncio.to_thread(a_finished.wait, 5)
        control_b = await asyncio.wait_for(task_b, 5)
        assert json.loads(path.read_text(encoding="utf-8"))["port"] == 22222
        assert [p.name for p in tmp_path.iterdir()] == [path.name]
        async with control_b:
            pass
        assert not path.exists()

    asyncio.run(run())


def test_unlink_if_token_only_removes_matching_endpoint(tmp_path):
    path = tmp_path / "control-1.json"
    path.write_text(json.dumps({"port": 2, "token": "newer"}), encoding="utf-8")
    server._unlink_if_token(path, "older")
    assert path.exists()
    server._unlink_if_token(path, "newer")
    assert not path.exists()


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
