"""Windows control channel: loopback TCP port + per-run token.

The token server and the endpoint reader are plain asyncio TCP, so they are
tested on every platform; the end-to-end serve test runs only on Windows.
"""

from __future__ import annotations

import asyncio
import json
import sys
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


def test_control_endpoint_is_singleton_across_concurrent_startups(tmp_path):
    async def run():
        path = tmp_path / "control-singleton.json"
        results = await asyncio.gather(
            server._start_windows_control(server.Hub(Config()), path),
            server._start_windows_control(server.Hub(Config()), path),
            return_exceptions=True,
        )
        controls = [result for result in results if not isinstance(result, BaseException)]
        failures = [result for result in results if isinstance(result, BaseException)]
        assert len(controls) == 1
        assert len(failures) == 1 and isinstance(failures[0], RuntimeError)
        assert "control endpoint is already in use" in str(failures[0])

        first = controls[0]
        try:
            endpoint = json.loads(path.read_text(encoding="utf-8"))
            assert endpoint["token"]
        finally:
            await first.__aexit__(None, None, None)

        # The advisory lock is released only after the old listener is closed.
        replacement = await server._start_windows_control(server.Hub(Config()), path)
        await replacement.__aexit__(None, None, None)
        assert not path.exists()

    asyncio.run(run())


def test_bridge_reads_the_endpoint_or_falls_back(tmp_path):
    async def run():
        async def handler(reader, writer):
            request = json.loads(await reader.readline())
            if request.get("op") == "ping":
                writer.write(json.dumps({
                    "ok": True, "service": "freefall-control", "version": 1
                }).encode() + b"\n")
                await writer.drain()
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


def test_bridge_rejects_a_listener_that_does_not_speak_freefall(tmp_path):
    async def run():
        async def handler(reader, writer):
            await reader.readline()
            writer.write(b'{"ok":true}\n')
            await writer.drain()
            writer.close()

        listener = await asyncio.start_server(handler, "127.0.0.1", 0)
        port = listener.sockets[0].getsockname()[1]
        path = tmp_path / "stale.json"
        path.write_text(json.dumps({"port": port, "token": "tok-123"}), encoding="utf-8")
        assert await Bridge._open_windows(path) is None
        listener.close()
        await listener.wait_closed()

    asyncio.run(run())


def test_bridge_closes_probe_writer_when_the_handshake_fails(tmp_path, monkeypatch):
    async def run():
        class Writer:
            closed = False
            waited = False

            def write(self, _data):
                pass

            async def drain(self):
                raise OSError("reset during probe")

            def close(self):
                self.closed = True

            async def wait_closed(self):
                self.waited = True

        class Reader:
            async def readline(self):
                return b""

        writer = Writer()

        async def fake_open_connection(*_args, **_kwargs):
            return Reader(), writer

        monkeypatch.setattr(asyncio, "open_connection", fake_open_connection)
        path = tmp_path / "probe.json"
        path.write_text(json.dumps({"port": 43210, "token": "tok"}), encoding="utf-8")
        assert await Bridge._open_windows(path) is None
        assert writer.closed
        assert writer.waited

    asyncio.run(run())


def test_bridge_falls_back_when_a_probe_listener_closes_before_the_request(tmp_path, monkeypatch):
    async def run():
        async def handler(reader, writer):
            request = json.loads(await reader.readline())
            if request.get("op") == "ping":
                writer.write(json.dumps({
                    "ok": True, "service": "freefall-control", "version": 1
                }).encode() + b"\n")
                await writer.drain()
            writer.close()

        listener = await asyncio.start_server(handler, "127.0.0.1", 0)
        port = listener.sockets[0].getsockname()[1]
        endpoint = tmp_path / "stale-after-probe.json"
        endpoint.write_text(json.dumps({"port": port, "token": "tok-123"}), encoding="utf-8")
        import freefall.mcp as mcp

        monkeypatch.setattr(mcp.sys, "platform", "win32")
        monkeypatch.setattr(mcp, "socket_path", lambda _port: endpoint)
        bridge = Bridge()
        try:
            assert isinstance(await bridge.call("tasks"), list)
        finally:
            await bridge.close()
            listener.close()
            await listener.wait_closed()

    asyncio.run(run())


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only end to end")
def test_windows_serve_and_bridge_end_to_end(monkeypatch, tmp_path):
    import freefall.mcp as mcp

    async def run():
        ready = asyncio.get_running_loop().create_future()
        real_listen = server.listen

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
