"""Autorelease pool drainage for ScreenCaptureKit grabs and idle shutdown for local MCP capture."""

import asyncio
import sys
import time
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

from freefall.capture import backends, capturer
from freefall.capture.gate import ChangeGate
from freefall.clock import SessionClock
from freefall.config import Config
from freefall.server.session import Session
from freefall.types import DisplayGeometry, Frame


def _display() -> DisplayGeometry:
    return DisplayGeometry(display_id=1, x=0.0, y=0.0, width_pt=1280.0, height_pt=800.0, scale=2.0)


def test_sck_backend_grab_drains_autorelease_pool():
    events: list[str] = []

    @contextmanager
    def fake_pool():
        events.append("enter")
        try:
            yield
        finally:
            events.append("exit")

    fake_cfg = Mock()
    fake_sck = SimpleNamespace(
        SCStreamConfiguration=SimpleNamespace(alloc=lambda: SimpleNamespace(init=lambda: fake_cfg)),
        SCScreenshotManager=SimpleNamespace(
            captureImageWithFilter_configuration_completionHandler_=lambda filt, cfg, hnd: hnd(object(), None)
        ),
    )
    fake_err_sck = SimpleNamespace(
        SCStreamConfiguration=SimpleNamespace(alloc=lambda: SimpleNamespace(init=lambda: fake_cfg)),
        SCScreenshotManager=SimpleNamespace(
            captureImageWithFilter_configuration_completionHandler_=lambda filt, cfg, hnd: hnd(None, "boom")
        ),
    )

    with patch.dict(sys.modules, {"ScreenCaptureKit": fake_sck}):
        backend = backends.SCKBackend()
        backend._get_filter = Mock(return_value=object())
        expected_img = Image.new("RGB", (64, 40))

        with (
            patch.object(backends, "_autorelease_pool", fake_pool),
            patch.object(backends, "_cgimage_to_pil", return_value=expected_img),
        ):
            out = backend.grab(_display(), 1280)
            assert out is expected_img
            assert events == ["enter", "exit"]

        events.clear()
        with (
            patch.dict(sys.modules, {"ScreenCaptureKit": fake_err_sck}),
            patch.object(backends, "_autorelease_pool", fake_pool),
        ):
            try:
                backend.grab(_display(), 1280)
                raise AssertionError("expected CaptureError")
            except backends.CaptureError:
                pass
            assert events == ["enter", "exit"]


def test_capturer_run_drains_autorelease_pool_per_iteration():
    events: list[str] = []

    @contextmanager
    def fake_pool():
        events.append("enter")
        try:
            yield
        finally:
            events.append("exit")

    class FastBackend:
        name = "fake"

        def grab(self, display, max_edge):
            return Image.new("RGB", (64, 40))

    c = capturer.Capturer(
        FastBackend(),
        _display(),
        SessionClock(),
        fps=50.0,
        gate=ChangeGate(threshold=0.0, heartbeat_s=0.0),
    )

    with patch.object(capturer, "_autorelease_pool", fake_pool):
        c.start()
        try:
            deadline = time.monotonic() + 2.0
            while c.stats["grabs"] < 2 and time.monotonic() < deadline:
                time.sleep(0.01)
        finally:
            c.stop()

    assert c.stats["grabs"] >= 2
    assert len(events) == c.stats["grabs"] * 2
    assert events[0::2] == ["enter"] * c.stats["grabs"]
    assert events[1::2] == ["exit"] * c.stats["grabs"]


def test_local_session_idle_stops_capture_and_restarts_fresh():
    async def run():
        s = Session(Config(decider="fake"))
        s.capture_idle_s = 0.05
        starts = 0
        stops = 0

        def make_capturer(backend, display, clock, ring, **kwargs):
            def start():
                nonlocal starts
                starts += 1
                # Push slightly after the clock mark so await self.fresh() sees a new frame.
                ring.push(Frame(b"\xff\xd8jpeg", 64, 40, clock.now() + 0.001))
                return cap

            def stop():
                nonlocal stops
                stops += 1

            cap = SimpleNamespace(start=start, stop=stop)
            return cap

        try:
            with (
                patch("freefall.capture.backends.make_backend", return_value=object()),
                patch("freefall.capture.displays.pick_display", return_value=_display()),
                patch("freefall.capture.capturer.Capturer", side_effect=make_capturer),
            ):
                first = await s.call("observe")
                assert first["seq"] == 1
                assert starts == 1 and stops == 0
                assert s.capture is not None

                await asyncio.sleep(0.12)
                assert stops == 1
                assert s.capture is None
                assert s.fresh_after is not None

                second = await s.call("observe")
                assert second["seq"] == 2
                assert starts == 2
                assert s.capture is not None
        finally:
            await s.close()

    asyncio.run(run())


def test_local_session_keeps_capture_while_job_running():
    async def run():
        s = Session(Config(decider="fake"))
        s.capture_idle_s = 0.05
        stops = 0
        release = asyncio.Event()

        def make_capturer(backend, display, clock, ring, **kwargs):
            def start():
                ring.push(Frame(b"\xff\xd8jpeg", 64, 40, clock.now() + 0.001))
                return cap

            def stop():
                nonlocal stops
                stops += 1

            cap = SimpleNamespace(start=start, stop=stop)
            return cap

        async def busy_job():
            await release.wait()

        try:
            with (
                patch("freefall.capture.backends.make_backend", return_value=object()),
                patch("freefall.capture.displays.pick_display", return_value=_display()),
                patch("freefall.capture.capturer.Capturer", side_effect=make_capturer),
            ):
                s.job = asyncio.create_task(busy_job())
                await s.call("observe")
                await asyncio.sleep(0.12)
                assert stops == 0 and s.capture is not None

                release.set()
                await s.job
                await asyncio.sleep(0.12)
                assert stops == 1 and s.capture is None
        finally:
            release.set()
            await s.close()

    asyncio.run(run())


def test_local_session_close_cancels_idle_timer():
    async def run():
        s = Session(Config(decider="fake"))
        s.capture_idle_s = 60.0
        stops = 0

        def make_capturer(backend, display, clock, ring, **kwargs):
            def start():
                ring.push(Frame(b"\xff\xd8jpeg", 64, 40, clock.now() + 0.001))
                return cap

            def stop():
                nonlocal stops
                stops += 1

            cap = SimpleNamespace(start=start, stop=stop)
            return cap

        with (
            patch("freefall.capture.backends.make_backend", return_value=object()),
            patch("freefall.capture.displays.pick_display", return_value=_display()),
            patch("freefall.capture.capturer.Capturer", side_effect=make_capturer),
        ):
            await s.call("observe")
            handle = s._capture_idle_handle
            assert handle is not None and not handle.cancelled()
            await s.close()
            assert handle.cancelled()
            assert s._capture_idle_handle is None
            assert s.capture is None
            assert stops == 1

    asyncio.run(run())
