"""Windows control channel: loopback TCP port + per-run token.

The token server and the endpoint reader are plain asyncio TCP, so they are
tested on every platform; the end-to-end serve test runs only on Windows.
"""

from __future__ import annotations

import asyncio
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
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


def test_control_port_offloads_file_io_and_cleans_up_on_write_error(monkeypatch, tmp_path):
    async def run():
        calls = []
        loop = asyncio.get_running_loop()
        real_run = loop.run_in_executor

        def track(executor, fn, *args):
            calls.append(fn)
            return real_run(executor, fn, *args)

        monkeypatch.setattr(loop, "run_in_executor", track)
        path = tmp_path / "control-offload.json"
        control = await server._start_windows_control(server.Hub(Config()), path)
        async with control:
            assert path.exists()
            assert server._write_windows_control in calls
        assert not path.exists()
        assert len(calls) == 2

        # A write failure closes the server and leaves no temp file behind.
        def fail_replace(_src, _dst):
            raise OSError("disk full")

        monkeypatch.setattr(server.os, "replace", fail_replace)
        bad = tmp_path / "control-fail.json"
        with pytest.raises(OSError, match="disk full"):
            await server._start_windows_control(server.Hub(Config()), bad)
        assert not bad.exists()
        assert not list(tmp_path.glob("control-fail.json.*"))

    asyncio.run(run())


def test_windows_control_aexit_closes_listener_on_error_and_cancellation(monkeypatch, tmp_path):
    async def run():
        class StubServer:
            def __init__(self):
                self.closed = 0
                self.waited = 0

            def close(self):
                self.closed += 1

            async def wait_closed(self):
                self.waited += 1

        # 1. PermissionError from unlink still closes and awaits wait_closed.
        srv = StubServer()
        ctrl = server._WindowsControl(srv, tmp_path / "perm.json")
        orig_unlink = server.Path.unlink

        def deny_unlink(self, missing_ok=False):
            if self.name == "perm.json":
                raise PermissionError("locked")
            return orig_unlink(self, missing_ok=missing_ok)

        monkeypatch.setattr(server.Path, "unlink", deny_unlink)
        with pytest.raises(PermissionError, match="locked"):
            await ctrl.__aexit__(None, None, None)
        assert srv.closed == 1 and srv.waited == 1

        # 2. Cancellation while unlink is running still closes and awaits wait_closed.
        started = threading.Event()
        release = threading.Event()

        def blocking_unlink(self, missing_ok=False):
            if self.name == "cancel.json":
                started.set()
                release.wait(2)
                return None
            return orig_unlink(self, missing_ok=missing_ok)

        monkeypatch.setattr(server.Path, "unlink", blocking_unlink)
        srv2 = StubServer()
        ctrl2 = server._WindowsControl(srv2, tmp_path / "cancel.json")
        task = asyncio.create_task(ctrl2.__aexit__(None, None, None))
        assert await asyncio.to_thread(started.wait, 2)
        task.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert srv2.closed == 1 and srv2.waited == 1

    asyncio.run(run())


def test_start_windows_control_cancellation_cleans_published_file_and_keeps_existing_on_error(monkeypatch, tmp_path):
    async def run():
        # 1. Cancelled right before os.replace succeeds: waits for writer, removes published file.
        at_replace = threading.Event()
        release = threading.Event()
        real_replace = server.os.replace

        def gated_replace(src, dst):
            at_replace.set()
            release.wait(2)
            return real_replace(src, dst)

        monkeypatch.setattr(server.os, "replace", gated_replace)
        path = tmp_path / "cancel-start.json"
        task = asyncio.create_task(server._start_windows_control(server.Hub(Config()), path))
        assert await asyncio.to_thread(at_replace.wait, 2)
        task.cancel()
        await asyncio.sleep(0.02)
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not path.exists()

        # 2. Replace failure leaves any pre-existing file untouched.
        existing = tmp_path / "existing.json"
        existing.write_text('{"keep": true}', encoding="utf-8")

        def fail_replace(_src, _dst):
            raise OSError("replace failed")

        monkeypatch.setattr(server.os, "replace", fail_replace)
        with pytest.raises(OSError, match="replace failed"):
            await server._start_windows_control(server.Hub(Config()), existing)
        assert existing.read_text(encoding="utf-8") == '{"keep": true}'

    asyncio.run(run())


@pytest.mark.parametrize("then", ["unlink fails", "cancelled again", "loop ends"])
def test_cancelled_publish_always_closes_the_listener(monkeypatch, tmp_path, then):
    path = tmp_path / "control.json"
    at_replace, replace, at_unlink, unlink = (threading.Event() for _ in range(4))
    real_replace, real_unlink, real_start = server.os.replace, server.Path.unlink, asyncio.start_server
    listeners, tasks = [], []

    def gated_replace(src, dst):
        at_replace.set()
        assert replace.wait(5)
        real_replace(src, dst)

    def gated_unlink(self, missing_ok=False):
        at_unlink.set()
        if then == "unlink fails":
            raise PermissionError("locked")
        assert then != "cancelled again" or unlink.wait(5)
        real_unlink(self, missing_ok=missing_ok)

    async def start_server(*args, **kwargs):
        listeners.append(await real_start(*args, **kwargs))
        return listeners[-1]

    monkeypatch.setattr(server.os, "replace", gated_replace)
    monkeypatch.setattr(server.Path, "unlink", gated_unlink)
    monkeypatch.setattr(asyncio, "start_server", start_server)

    async def run():
        task = asyncio.create_task(server._start_windows_control(server.Hub(Config()), path))
        tasks.append(task)
        assert await asyncio.to_thread(at_replace.wait, 5)
        if then == "loop ends":  # asyncio.run cancels every task, then waits for the threads
            threading.Timer(0.1, replace.set).start()
            return
        task.cancel()
        await asyncio.sleep(0.02)
        replace.set()
        if then == "cancelled again":
            assert await asyncio.to_thread(at_unlink.wait, 5)
            task.cancel()
            await asyncio.sleep(0.02)
            unlink.set()
        with pytest.raises(PermissionError if then == "unlink fails" else asyncio.CancelledError):
            await task

    asyncio.run(run())
    assert not listeners[0].is_serving()
    assert path.exists() == (then == "unlink fails")


def test_cancelled_exit_removes_the_endpoint_when_every_thread_is_busy(tmp_path):
    path = tmp_path / "control.json"
    release = threading.Event()

    async def run():
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(max_workers=1))
        control = await server._start_windows_control(server.Hub(Config()), path)
        loop.run_in_executor(None, release.wait, 5)
        task = asyncio.create_task(control.__aexit__(None, None, None))
        await asyncio.sleep(0.02)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        release.set()

    asyncio.run(run())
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
