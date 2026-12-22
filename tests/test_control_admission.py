"""A control callback accepted before shutdown may start after its snapshot."""

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import freefall.server as server
from freefall.config import Config
from ws_test_server import socket_dir


@pytest.mark.parametrize("transport", ["unix", "tcp"])
def test_shutdown_rejects_accepted_but_not_started_control_callback(monkeypatch, transport):
    if transport == "unix" and sys.platform == "win32":
        pytest.skip("Unix sockets are unavailable on Windows")

    async def run():
        callback_started, cancellation_done = asyncio.Event(), asyncio.Event()
        release = asyncio.Event()
        hubs, snapshots, children = [], [], []
        brain = None
        writer = None

        class App:
            called = False

            async def call(self, **request):
                self.called = True
                await release.wait()
                return "synthetic"

        app = App()
        original = server.Hub

        class RecordingHub(original):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                hubs.append(self)

            def control(self, reader, output, **kwargs):
                # The protocol schedules the returned coroutine after this callback.
                brain.cancel()

                async def invoke():
                    children.append(asyncio.current_task())
                    callback_started.set()
                    await super(RecordingHub, self).control(reader, output, **kwargs)

                return invoke()

            async def cancel_control(self):
                snapshots.append(len(self._control_tasks))
                await super().cancel_control()
                cancellation_done.set()

        with socket_dir() as directory:
            path = Path(directory) / ("control.sock" if transport == "unix" else "control.json")
            monkeypatch.setattr(server, "Hub", RecordingHub)
            monkeypatch.setattr(server, "socket_path", lambda port: path)
            monkeypatch.setattr(server, "take_owner_token", lambda: None)
            if transport == "tcp":
                # Only the server branch changes; pathlib and the event loop stay native.
                monkeypatch.setattr(server, "sys", SimpleNamespace(platform="win32"))
            brain = asyncio.create_task(server.serve("127.0.0.1", 0, Config(provider="fake", decider="fake")))
            try:
                async with asyncio.timeout(3):
                    while not path.exists():
                        await asyncio.sleep(0)
                hubs[0].sessions.add(app)
                auth = {}
                if transport == "unix":
                    reader, writer = await asyncio.open_unix_connection(str(path))
                else:
                    endpoint = json.loads(path.read_text())
                    auth = {"token": endpoint["token"]}
                    reader, writer = await asyncio.open_connection("127.0.0.1", endpoint["port"])
                try:
                    writer.write(json.dumps({"op": "observe", **auth}).encode() + b"\n")
                    await writer.drain()
                except (BrokenPipeError, ConnectionResetError):
                    pass  # Rejecting a callback during shutdown may close it first.
                async with asyncio.timeout(3):
                    await callback_started.wait()
                    await cancellation_done.wait()
                finished = False
                try:
                    async with asyncio.timeout(1):
                        await asyncio.shield(brain)
                except asyncio.CancelledError:
                    finished = True
                except TimeoutError:
                    pass
                assert snapshots == [0], "the callback must miss the active-request snapshot"
                assert finished, "late callback held shutdown after the empty cancellation snapshot"
                assert not app.called, "a callback that starts during shutdown must not call the app"
                async with asyncio.timeout(1):
                    try:
                        answer = await reader.read()
                    except ConnectionResetError:
                        answer = b""  # Closing with unread request bytes may reset the connection.
                    assert answer == b""
                assert not hubs[0]._control_tasks
                if transport == "tcp":
                    assert not path.exists(), "shutdown must remove the token endpoint"
            finally:
                release.set()
                async with asyncio.timeout(3):
                    await asyncio.gather(*children, return_exceptions=True)
                if not brain.done():
                    try:
                        async with asyncio.timeout(3):
                            await asyncio.shield(brain)
                    except asyncio.CancelledError:
                        pass
                if not brain.done():
                    brain.cancel()
                    await asyncio.gather(brain, return_exceptions=True)
                if writer is not None:
                    writer.close()
                    try:
                        await writer.wait_closed()
                    except (BrokenPipeError, ConnectionResetError):
                        pass

    asyncio.run(run())


def test_windows_control_close_stops_accepting_before_context_exit(tmp_path):
    async def run():
        path = tmp_path / "control.json"
        control = await server._start_windows_control(server.Hub(Config()), path)
        async with control:
            assert control.server.is_serving()
            control.close()
            control.close()
            assert not control.server.is_serving()
            assert path.exists(), "context exit owns endpoint cleanup"
        assert not path.exists()

    asyncio.run(run())
