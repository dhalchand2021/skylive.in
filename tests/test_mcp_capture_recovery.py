"""Local MCP observation after a long capture outage (public #1962).

Advance retry timers without a wall-clock wait or a capture thread.
The recovered screen is deliberately identical to the last good one.
"""

import asyncio
import json
from functools import partial
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from mcp.shared.memory import create_connected_server_and_client_session
from PIL import Image

from freefall.capture.capturer import Capturer
from freefall.config import Config
from freefall.mcp import build
from freefall.server.session import Session
from freefall.types import DisplayGeometry

FAILED_RESTARTS = 1024  # used to overflow on the next backoff calculation


@pytest.mark.parametrize("failure", ["backend", "first_grab"])
@pytest.mark.parametrize("recovery", ["timer", "observe"])
def test_local_mcp_recovers_after_a_capture_outage(monkeypatch, tmp_path, failure, recovery):
    class Screen:
        name = "synthetic"
        offline = False
        attempts = 0
        failed_grabs = 0

        def make(self, *_):
            self.attempts += 1
            if self.offline and failure == "backend":
                raise OSError("display unavailable")
            return self

        def grab(self, display, max_edge):
            if self.offline:
                self.failed_grabs += 1
                raise OSError("grab failed")
            return Image.new("RGB", (64, 40), "blue")

    screen = Screen()

    def lose(capture):
        # Run just the failed grab, even if the loss callback is missing.
        with patch.object(capture._stop, "wait", lambda _: capture.stop()):
            capture._run()

    def start(capture):
        if screen.offline:
            lose(capture)
        elif screen.attempts == 1:
            capture.capture_once()
        return capture  # on recovery the test controls when the first frame arrives

    monkeypatch.setattr("freefall.capture.backends.make_backend", screen.make)
    monkeypatch.setattr("freefall.capture.displays.pick_display", lambda _: DisplayGeometry(1, 0, 0, 64, 40, 1))
    monkeypatch.setattr(Capturer, "start", start)
    # This fixture models local capture on macOS, even when pytest runs on Linux.
    monkeypatch.setattr("freefall.server.session.sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr("freefall.server.session.log", lambda *_: None)

    async def run():
        session = Session(Config(provider="fake", decider="fake", data_dir=str(tmp_path), log_sessions=False))
        loop = asyncio.get_running_loop()
        schedule = loop.call_later
        retries = []

        def later(delay, callback, *args, **kwargs):
            if callback != getattr(session, "_retry_local_capture", None):
                return schedule(delay, callback, *args, **kwargs)
            timer = asyncio.TimerHandle(loop.time() + delay, callback, args, loop)
            retries.append((delay, timer, partial(callback, *args)))
            return timer

        def fire():
            assert len(retries) == 1, "expected one automatic capture retry"
            _, timer, callback = retries.pop()
            assert not timer.cancelled()
            callback()

        monkeypatch.setattr(loop, "call_later", later)
        async with create_connected_server_and_client_session(build(session)) as client:

            async def expect_held():
                held = await client.call_tool("freefall_observe", {})
                assert held.isError and all(part.type != "image" for part in held.content)
                assert "screen capture failed" in held.content[0].text

            first = await client.call_tool("freefall_observe", {})
            assert not first.isError
            old = session.ring.newest()
            screen.offline = True
            lose(session.capture)
            await asyncio.sleep(0)  # deliver the worker's loss notification

            # Do not call observe during the outage: it can start a new capture itself.
            for _ in range(FAILED_RESTARTS):
                fire()
                await asyncio.sleep(0)
            assert screen.failed_grabs == (1 if failure == "backend" else FAILED_RESTARTS + 1)
            assert screen.attempts == FAILED_RESTARTS + 1 and session.frame_hold(old)
            assert len(retries) == 1 and retries[0][0] == 5.0
            assert not (await client.call_tool("freefall_tasks", {})).isError
            assert screen.attempts == FAILED_RESTARTS + 1

            screen.offline = False
            if recovery == "timer":
                fire()
            else:
                await expect_held()  # observe starts capture before the 5 s retry is due
            assert screen.attempts == FAILED_RESTARTS + 2 and session.capture is not None
            capture = session.capture
            await expect_held()  # the replacement started but has no frame yet
            with patch.object(capture, "on_frame") as notify:
                new = capture.capture_once()
                notify.assert_called_once_with(new)
                await expect_held()  # new pixels in the ring, notification still queued
            if recovery == "observe":
                assert not retries[0][1].cancelled()  # no frame notification yet
            capture.on_frame(new)
            await asyncio.sleep(0)

            if recovery == "observe":
                # The new frame must retire the old wait, even for identical pixels.
                assert len(retries) == 1
                _, pending, _ = retries.pop()
                assert pending.cancelled()

            again = await client.call_tool("freefall_observe", {})
            assert not again.isError and screen.attempts == FAILED_RESTARTS + 2
            assert json.loads(again.content[0].text)["seq"] > json.loads(first.content[0].text)["seq"]
            assert again.content[1].data == first.content[1].data
            assert session.frame_hold(old) and not session.frame_hold(new)

            screen.offline = True
            lose(capture)
            await asyncio.sleep(0)
            assert len(retries) == 1 and retries[0][0] == 0.5
            assert not retries[0][1].cancelled()
            if recovery == "observe":
                fire()  # still offline: the new retry runs on its own and backs off from scratch
                await asyncio.sleep(0)
                assert screen.attempts == FAILED_RESTARTS + 3
                assert len(retries) == 1 and retries[0][0] == 1.0
                assert not retries[0][1].cancelled()
        assert retries[0][1].cancelled()

    asyncio.run(run())
