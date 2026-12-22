"""Native desktop protocol, mode/privacy gates and cleanup with owned fixtures."""
import asyncio
import importlib.util
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace
import sys
import threading

import pytest
from PIL import Image

from freefall.config import Config
from freefall.types import DisplayGeometry
from freefall.server.session import Session
from freefall.types import Frame
from freefall.windows_session import NativeLane, WindowsSession


class Events:
    def __init__(self):
        self.items = []

    def emit(self, kind, **data):
        self.items.append((kind, data))

    def log(self, text):
        self.items.append(("log", dict(text=text)))


class Capture:
    def __init__(self, **kwargs):
        self.options = kwargs
        self.closed = False
        self.lost = False
        self.last_error = None
        self.region = [-1920, -100, 960, 480]
        output = io.BytesIO()
        Image.new("RGB", (120, 60), (30, 80, 180)).save(output, format="JPEG")
        self.jpeg = output.getvalue()

    def start(self):
        pass

    def close(self):
        self.closed = True

    def frame(self):
        if self.lost:
            self.last_error = "target exited"
            return None
        return dict(jpeg=self.jpeg, width=120, height=60, region=list(self.region), display=2, windows=1)


class Monitor:
    error = None

    def __init__(self, killswitch, **callbacks):
        self.killswitch, self.callbacks = killswitch, callbacks
        self.closed = False

    def start(self):
        return self

    def stop(self):
        self.closed = True


class FailedMonitor(Monitor):
    def start(self):
        self.error = "could not install the Windows input hook"
        return self


class RaisingMonitor(Monitor):
    def start(self):
        raise RuntimeError("hook installation failed")


class Accessibility:
    def __init__(self):
        self.actions = []

    def elements(self, *args):
        return [dict(n=1, role="AXButton", title="Owned button", x=10, y=8, w=30, h=20)]

    def background(self, target, cmd, region, size, *, perform=None):
        action = (target, cmd.verb, list(region), list(size))
        allowed, _ = (True, self.actions.append(action)) if perform is None else perform(lambda: self.actions.append(action))
        return dict(ok=allowed, via="test-uia" if allowed else None,
                    error=None if allowed else "interrupted")

    def act(self, target, element, verb, text, *, perform=None):
        action = (target, verb, element, text)
        allowed, _ = (True, self.actions.append(action)) if perform is None else perform(lambda: self.actions.append(action))
        return dict(ok=allowed, error=None if allowed else "interrupted")


def make_client(tmp_path, **overrides):
    target = SimpleNamespace(pid=37, start_time=91, name="OwnedFixture")
    target_api = SimpleNamespace(
        resolve_target=lambda _q: target,
        frontmost_target=lambda: target,
        validate_target=lambda t: t == target,
        target_windows=lambda t: [dict(x=-1920, y=-100, w=960, h=480)],
        owns_point=lambda *args: True,
    )
    cfg = Config(provider="fake:demo", decider="local", data_dir=str(tmp_path), fps=0.2, max_turns=2)
    options = dict(capture_factory=Capture, accessibility=Accessibility(), targets=target_api,
        display_picker=lambda i: DisplayGeometry(2, -1920, -100, 960, 480, 1), monitor_factory=Monitor)
    options.update(overrides)
    return WindowsSession(cfg, Events(), **options)


def test_failed_drive_startup_unwinds_capture_and_monitor(tmp_path):
    captures, monitors = [], []

    def capture_factory(**kwargs):
        value = Capture(**kwargs)
        captures.append(value)
        return value

    def monitor_factory(*args, **kwargs):
        value = FailedMonitor(*args, **kwargs)
        monitors.append(value)
        return value

    async def run():
        client = make_client(tmp_path, capture_factory=capture_factory, monitor_factory=monitor_factory)
        with pytest.raises(ValueError, match="mode unavailable"):
            await client.open(dict(mode="drive", drive_consent=True, speech=False), control=False)
        assert client.closed
        assert captures and captures[0].closed
        assert monitors and monitors[0].closed
        assert client.capture_lane.closed and client.ax_lane.closed

    asyncio.run(run())


def test_monitor_start_exception_also_unwinds_resources(tmp_path):
    captures, monitors = [], []

    def capture_factory(**kwargs):
        value = Capture(**kwargs)
        captures.append(value)
        return value

    def monitor_factory(*args, **kwargs):
        value = RaisingMonitor(*args, **kwargs)
        monitors.append(value)
        return value

    async def run():
        client = make_client(tmp_path, capture_factory=capture_factory, monitor_factory=monitor_factory)
        with pytest.raises(RuntimeError, match="hook installation"):
            await client.open(dict(mode="dry-run", speech=False), control=False)
        assert client.closed
        assert captures and captures[0].closed
        assert monitors and monitors[0].closed
        assert client.capture_lane.closed and client.ax_lane.closed

    asyncio.run(run())


def test_rollback_survives_cancelled_control_cleanup(tmp_path, monkeypatch):
    captures, monitors = [], []

    class CancellingControl:
        path = tmp_path / "control.json"

        async def __aexit__(self, *_args):
            raise asyncio.CancelledError()

    async def fake_start_control(_hub, _path):
        return CancellingControl()

    def capture_factory(**kwargs):
        value = Capture(**kwargs)
        captures.append(value)
        return value

    def monitor_factory(*args, **kwargs):
        value = Monitor(*args, **kwargs)
        monitors.append(value)
        return value

    monkeypatch.setattr("freefall.windows_session.socket_path", lambda _port: tmp_path / "control.json")
    monkeypatch.setattr("freefall.windows_session._start_windows_control", fake_start_control)

    async def run():
        client = make_client(tmp_path, capture_factory=capture_factory, monitor_factory=monitor_factory)

        async def fail_publish():
            raise RuntimeError("publish failed")

        client.session.publish_tasks = fail_publish
        with pytest.raises(RuntimeError, match="publish failed"):
            await client.open(dict(mode="dry-run", speech=False))
        assert client.capture_lane.closed and client.ax_lane.closed
        for _ in range(100):
            if captures and captures[0].closed:
                break
            await asyncio.sleep(0.01)
        assert captures and captures[0].closed
        assert monitors and monitors[0].closed

    asyncio.run(run())


def test_audio_close_runs_even_when_input_stop_fails(tmp_path):
    class BrokenAudio:
        def __init__(self):
            self.closed = False

        async def stop_input(self):
            raise OSError("device disappeared")

        def interrupt(self):
            pass

        def close(self):
            self.closed = True

    async def run():
        client = make_client(tmp_path)
        await client.open(dict(mode="dry-run", speech=False), control=False)
        audio = BrokenAudio()
        client.audio = audio
        await client.close()
        assert audio.closed

    asyncio.run(run())


def test_audio_end_still_submits_when_pointer_lookup_fails(tmp_path, monkeypatch):
    class FakeAudio:
        stopped = False

        async def stop_input(self):
            self.stopped = True

        def interrupt(self):
            pass

        def close(self):
            pass

    def unavailable_pointer():
        raise RuntimeError("cursor unavailable")

    async def run():
        audio = FakeAudio()
        client = make_client(tmp_path, audio_factory=lambda *args, **kwargs: audio)
        received = []

        async def receive(message):
            received.append(json.loads(message))

        try:
            await client.open(dict(mode="dry-run", speech=False), control=False)
            client.session.receive = receive
            client.session.audio.extend(b"\x01\x00")
            monkeypatch.setattr("freefall.capture.displays.cursor_position", unavailable_pointer)
            await client.handle(dict(type="audio.end"))
            assert audio.stopped
            assert received == [dict(type="input.audio.end", data={})]
        finally:
            await client.close()

    asyncio.run(run())


def test_audio_stop_failure_does_not_abort_session_cleanup(tmp_path, monkeypatch):
    class BrokenAudio:
        def __init__(self):
            self.stop_calls = 0

        async def stop_input(self):
            self.stop_calls += 1
            raise OSError("device disappeared")

        def interrupt(self):
            pass

        def close(self):
            pass

    async def run():
        client = make_client(tmp_path, audio_factory=lambda *args, **kwargs: BrokenAudio())
        calls = []

        async def live_stop():
            calls.append("live_stop")

        async def session_stop():
            calls.append("session_stop")

        async def receive(message):
            calls.append(("receive", json.loads(message)))

        monkeypatch.setattr("freefall.capture.displays.cursor_position", lambda: None)
        try:
            await client.open(dict(mode="dry-run", speech=False), control=False)
            client._audio()
            client.session.live_stop = live_stop
            client.session.stop = session_stop
            client.session.receive = receive

            with pytest.raises(OSError, match="device disappeared"):
                await client.handle(dict(type="stop"))
            assert calls == ["live_stop", "session_stop"]

            calls.clear()
            with pytest.raises(OSError, match="device disappeared"):
                await client.handle(dict(type="live.stop"))
            assert calls == ["live_stop"]

            calls.clear()
            client.session.audio.extend(b"\x01\x00")
            with pytest.raises(OSError, match="device disappeared"):
                await client.handle(dict(type="audio.end"))
            assert calls == [("receive", dict(type="input.audio.end", data={}))]
        finally:
            await client.close()

    asyncio.run(run())


def test_scheduled_interrupt_is_dropped_after_close_or_loop_shutdown(tmp_path):
    async def run():
        client = make_client(tmp_path)
        scheduled = []
        client.loop = SimpleNamespace(call_soon_threadsafe=scheduled.append)
        client._schedule_interrupt("escape")
        assert len(scheduled) == 1
        await client.close()
        epoch = client.epoch
        scheduled[0]()
        await asyncio.sleep(0)
        assert client.epoch == epoch

        class ClosedLoop:
            def call_soon_threadsafe(self, _callback):
                raise RuntimeError("Event loop is closed")

        client.closed = False
        client.loop = ClosedLoop()
        client._schedule_interrupt("escape")

    asyncio.run(run())


def test_failed_input_monitor_cannot_rearm_drive(tmp_path):
    async def run():
        client = make_client(tmp_path)
        try:
            await client.open(dict(mode="dry-run", speech=False), control=False)
            client.monitor.error = "hook thread stopped"
            client.session.consent = True
            with pytest.raises(ValueError, match="monitoring"):
                client.session.validate_mode("drive")
            client.session.mode = "drive"
            with pytest.raises(ValueError, match="monitoring"):
                client.rearm()
        finally:
            await client.close()

    asyncio.run(run())


def test_exited_input_monitor_cannot_rearm_drive(tmp_path):
    async def run():
        client = make_client(tmp_path)
        try:
            await client.open(dict(mode="dry-run", speech=False), control=False)
            client.monitor._thread = SimpleNamespace(is_alive=lambda: False)
            client.session.consent = True
            client.session.mode = "drive"
            with pytest.raises(ValueError, match="monitoring"):
                client.session.validate_mode("drive")
            with pytest.raises(ValueError, match="monitoring"):
                client.rearm()
        finally:
            await client.close()

    asyncio.run(run())


def test_exited_input_monitor_is_not_advertised_as_drive(tmp_path):
    class ExitedMonitor(Monitor):
        def start(self):
            self._thread = SimpleNamespace(is_alive=lambda: False)
            return self

    async def run():
        client = make_client(tmp_path, monitor_factory=ExitedMonitor)
        try:
            await client.open(dict(mode="dry-run", speech=False), control=False)
            assert "drive" not in client.session.modes
            ready = [data for kind, data in client.events.items if kind == "ready"]
            assert ready and "drive" not in ready[-1]["modes"]
        finally:
            await client.close()

    asyncio.run(run())


def test_native_lane_cleanup_does_not_wait_for_a_stuck_callback():
    async def run():
        lane = NativeLane("test-native-cleanup")
        entered, release, finished, cleaned = (threading.Event() for _ in range(4))

        def blocked():
            entered.set()
            assert release.wait(2)
            finished.set()

        async def invoke():
            with pytest.raises(asyncio.TimeoutError):
                await lane.call(blocked, timeout=0.05)

        try:
            task = asyncio.create_task(invoke())
            assert await asyncio.to_thread(entered.wait, 2)
            await task
            lane.close(cleaned.set)
            assert cleaned.wait(1)
            release.set()
            assert finished.wait(2)
        finally:
            release.set()
            lane.close()

    asyncio.run(run())


def test_native_lane_submission_racing_close_always_finishes():
    async def run():
        lane = NativeLane("test-native-lane-submit-close")
        submitted = threading.Barrier(2)
        outcomes = []

        async def submit():
            submitted.wait()
            try:
                outcomes.append(await lane.call(lambda: "finished", timeout=1))
            except (RuntimeError, asyncio.CancelledError):
                outcomes.append("closed")

        task = asyncio.create_task(submit())
        await asyncio.to_thread(submitted.wait)
        lane.close()
        await asyncio.wait_for(task, 1)
        assert outcomes in (["finished"], ["closed"])

    asyncio.run(run())


def test_fresh_frame_uses_sequence_when_clock_ticks_are_equal():
    async def run():
        session = Session(Config(provider="fake:demo", decider="local"))
        session.ring.push(Frame(b"one", 1, 1, 5.0))
        await session.stop(False)
        session.ring.push(Frame(b"two", 1, 1, 5.0))
        await session.fresh()
        await session.close()

    asyncio.run(run())


def command(client, line, **extra):
    return dict(cmd_id="owned-command", line=line, frame_seq=client.session.ring.seq,
        mode=client.session.mode, **extra)


def test_element_table_survives_new_frames_until_its_frame_expires(tmp_path, monkeypatch):
    async def run():
        client = make_client(tmp_path)
        monkeypatch.setattr(client.session.clock, "now", lambda: 1.0)
        try:
            await client.open(dict(mode="background", target=37, capture="app", speech=False), control=False)
            client.capture_task.cancel()
            await asyncio.gather(client.capture_task, return_exceptions=True)
            table = client.session.elements.latest
            seq = table.frame_seq
            item = command(client, "press #1", element=dict(table=table.table, n=1))
            for _ in range(12):
                await client.capture_once()
            assert seq in client.frames
            result = await client.execute(item)
            assert result["ok"], result
            assert len(client.ax.actions) == 1

            # Keeping the table must not extend the five-second input limit.
            monkeypatch.setattr(client.session.clock, "now", lambda: 7.0)
            assert (await client.execute(item))["error"] == "stale_target"
            assert len(client.ax.actions) == 1
            monkeypatch.setattr(client.session.clock, "now", lambda: 1.0)

            for _ in range(32):
                await client.capture_once()
            assert seq not in client.frames
            assert table.table not in client.tables
            assert len(client.tables) <= len(client.frames) <= 32
            assert (await client.execute(item))["error"] == "stale_target"
            assert len(client.ax.actions) == 1
        finally:
            await client.close()

    asyncio.run(run())


def test_missing_element_table_is_stale_instead_of_bad_command(tmp_path):
    async def run():
        client = make_client(tmp_path)
        try:
            await client.open(dict(mode="background", target=37, capture="app", speech=False), control=False)
            result = await client.execute(command(
                client, "press #1", element=dict(table="expired_table", n=1)
            ))
            assert result["error"] == "stale_target"
            assert client.ax.actions == []
        finally:
            await client.close()

    asyncio.run(run())


@pytest.mark.parametrize("mode,target,expected_no_activate,open_kind", [
    ("dry-run", None, None, "folder"),
    ("drive", None, False, "folder"),
    ("background", 37, True, "folder"),
    ("background", 37, True, "app"),
])
def test_open_uses_windows_session_route_for_each_mode(
    tmp_path, monkeypatch, mode, target, expected_no_activate, open_kind
):
    from freefall.act import open_win
    from freefall.act.open_win import OpenTarget

    resolved = OpenTarget(open_kind, "C:/Users/Test/Downloads", "fixture")
    launches = []
    monkeypatch.setattr(open_win, "resolve_open_target", lambda _text: resolved)
    monkeypatch.setattr(
        open_win,
        "launch_open_target",
        lambda value, **kwargs: launches.append((value, kwargs)),
    )

    async def run():
        client = make_client(tmp_path)
        options = dict(mode=mode, speech=False, capture="app" if target else "screen")
        if target is not None:
            options["target"] = target
        if mode == "drive":
            options["drive_consent"] = True
        try:
            await client.open(options, control=False)
            reply = await client.execute(command(client, 'open "Downloads"'))
            assert reply["ok"]
            if mode == "dry-run":
                assert reply["observed"]["planned_open"] == resolved.as_dict()
            else:
                assert reply["observed"]["opened_app"] == "Downloads"
                assert reply["observed"]["open"] == open_kind
        finally:
            await client.close()

    asyncio.run(run())
    if expected_no_activate is None:
        assert launches == []
    else:
        assert launches == [(resolved, {"no_activate": expected_no_activate})]


@pytest.mark.parametrize("mode,target,no_activate", [
    ("dry-run", None, None),
    ("drive", None, False),
    ("background", 37, True),
])
def test_4399_url_uses_validated_default_browser_route(tmp_path, monkeypatch, mode, target, no_activate):
    from freefall.act import open_win

    launches = []
    monkeypatch.setattr(open_win, "launch_open_target", lambda value, **kwargs: launches.append((value, kwargs)))

    async def run():
        client = make_client(tmp_path)
        options = dict(mode=mode, speech=False, capture="app" if target else "screen")
        if target is not None:
            options["target"] = target
        if mode == "drive":
            options["drive_consent"] = True
        try:
            await client.open(options, control=False)
            reply = await client.execute(command(client, 'open "https://www.4399.com/"'))
            assert reply["ok"]
            assert reply["observed"].get("open") == "url" if mode != "dry-run" else \
                reply["observed"]["planned_open"]["kind"] == "url"
        finally:
            await client.close()

    asyncio.run(run())
    if no_activate is None:
        assert launches == []
    else:
        assert len(launches) == 1 and launches[0][0].path == "https://www.4399.com/"
        assert launches[0][1] == {"no_activate": no_activate}


def test_private_background_uses_bound_uia_and_never_creates_global_input(tmp_path):
    async def run():
        def no_global(drive):
            raise AssertionError("Background cannot construct a global input backend")
        c = make_client(tmp_path, backend_factory=no_global)
        try:
            await c.open(dict(mode="background", target=37, capture="app", speech=False), control=False)
            assert c.capture.options["target"] == c.target
            assert c.capture.options["private"]
            reply = await c.execute(command(c, "click 20 15"))
            assert reply["ok"] and c.ax.actions[0][0] == c.target
            assert c.ax.actions[0][2] == [-1920, -100, 960, 480]
            table = c.session.elements.latest
            reply = await c.execute(command(c, "press #1", element=dict(table=table.table, n=1)))
            assert reply["ok"]
        finally:
            await c.close()
        assert c.monitor.closed
    asyncio.run(run())


def test_speech_and_confirmation_preferences_reach_the_shared_session(tmp_path):
    async def run():
        c = make_client(tmp_path)
        try:
            await c.open(dict(mode="dry-run", speech=True, speech_voice="openai", tts_voice="coral",
                               speech_rate=0.7, confirmations=False), control=False)
            assert c.session.confirmations is False
            settings = c._speech_config()
            assert settings["engine"] == "openai" and settings["voice"] == "coral"
            assert settings["rate"] == 0.7 and settings["enabled"] is True
        finally:
            await c.close()
    asyncio.run(run())


def test_stopped_session_fences_a_uiA_action_waiting_before_its_side_effect(tmp_path):
    class PausingAccessibility(Accessibility):
        def __init__(self):
            super().__init__()
            self.started = threading.Event()
            self.release = threading.Event()

        def background(self, target, cmd, region, size, *, perform=None):
            self.started.set()
            assert self.release.wait(3)
            return super().background(target, cmd, region, size, perform=perform)

    async def run():
        ax = PausingAccessibility()
        c = make_client(tmp_path, accessibility=ax)
        try:
            await c.open(dict(mode="background", target=37, capture="app", speech=False), control=False)
            action = asyncio.create_task(c.execute(command(c, "click 20 15")))
            assert await asyncio.to_thread(ax.started.wait, 2)
            await c.session.stop()
            ax.release.set()
            reply = await action
            assert not reply["ok"] and reply["error"] == "interrupted"
            assert ax.actions == []
        finally:
            ax.release.set()
            await c.close()
    asyncio.run(run())


def test_stop_waits_for_an_already_committed_uia_side_effect(tmp_path):
    from freefall.windows_session import ActionGate

    gate = ActionGate()
    entered, release = threading.Event(), threading.Event()
    order = []

    def side_effect():
        entered.set()
        assert release.wait(3)
        order.append("effect")

    action = threading.Thread(target=lambda: gate.perform(0, side_effect), daemon=True)
    action.start()
    assert entered.wait(2)
    stop_attempted = threading.Event()

    def stop():
        stop_attempted.set()
        gate.invalidate()
        order.append("stop-returned")

    stopper = threading.Thread(target=stop, daemon=True)
    stopper.start()
    assert stop_attempted.wait(2)
    release.set()
    action.join(2)
    stopper.join(2)
    assert order == ["effect", "stop-returned"]
    assert gate.perform(0, lambda: order.append("stale")) == (False, None)
    assert order == ["effect", "stop-returned"]


def test_guide_marks_are_global_and_mutating_input_is_refused(tmp_path):
    async def run():
        c = make_client(tmp_path, backend_factory=lambda _: pytest.fail("Guide constructed an input backend"))
        try:
            await c.open(dict(mode="guide", speech=False), control=False)
            assert (await c.execute(command(c, 'point 10 5 "Here"')))["ok"]
            marks = [data for kind, data in c.events.items if kind == "guide"]
            assert marks[-1] == dict(x=-1836.0, y=-56.0, label="Here")
            assert (await c.execute(command(c, "click 10 5")))["error"] == "guide_mode"
            assert (await c.execute(command(c, "open Downloads")))["error"] == "guide_mode"
        finally:
            await c.close()
    asyncio.run(run())


def test_dry_run_pointer_takeover_uses_standard_and_assistive_thresholds(tmp_path):
    async def run():
        c = make_client(tmp_path)
        interrupted = []
        try:
            await c.open(dict(mode="dry-run", pointer_tolerance="assistive", speech=False), control=False)
            c.session.job = asyncio.create_task(asyncio.sleep(30))
            c._schedule_interrupt = interrupted.append
            for point in ((0, 0), (10, 0), (20, 0)):
                c._pointer_move(*point)
            assert interrupted == []
            c._pointer_move(60, 0)
            assert interrupted == ["mouse_move"]
            assert c.killswitch.stopped
        finally:
            await c.close()
    asyncio.run(run())


@pytest.mark.parametrize("options", [dict(mode="drive"), dict(mode="background"), dict(capture="app")])
def test_consent_or_target_required_before_acting(tmp_path, options):
    async def run():
        c = make_client(tmp_path)
        try:
            with pytest.raises(ValueError):
                await c.open(options, control=False)
        finally:
            await c.close()
    asyncio.run(run())


def test_changed_crop_and_expired_element_table_are_refused(tmp_path):
    async def run():
        c = make_client(tmp_path)
        try:
            await c.open(dict(mode="background", target=37, capture="app", speech=False), control=False)
            old = command(c, "click 10 5")
            c.capture.region[0] += 5
            await c.capture_once()
            assert (await c.execute(old))["error"] == "stale_target"
            bad = command(c, "press #1", element=dict(table="expired", n=1))
            assert not (await c.execute(bad))["ok"]
            assert not c.ax.actions
        finally:
            await c.close()
    asyncio.run(run())


def test_capture_loss_stops_private_session_without_screen_fallback(tmp_path):
    async def run():
        c = make_client(tmp_path)
        try:
            await c.open(dict(mode="background", target=37, capture="app", speech=False), control=False)
            c.capture.lost = True
            await c.capture_once()
            assert c.capture_error and c.killswitch.stopped
            assert not (await c.execute(command(c, "click 10 5")))["ok"]
            assert c.capture.options["private"] and c.capture.options["target"] == c.target
        finally:
            await c.close()
    asyncio.run(run())


def test_accessibility_failure_does_not_pause_screen_capture(tmp_path):
    class BrokenAccessibility(Accessibility):
        def elements(self, *args):
            raise RuntimeError("UIA elements unavailable")

    async def run():
        client = make_client(tmp_path)
        try:
            await client.open(dict(mode="background", target=37, capture="app", speech=False), control=False)
            original_frontmost = client.targets.frontmost_target

            def fail_frontmost():
                raise RuntimeError("UIA frontmost unavailable")

            client.targets.frontmost_target = fail_frontmost
            before = client.session.ring.seq
            await client.capture_once()
            assert client.capture_error is None
            assert client.session.ring.seq > before

            client.targets.frontmost_target = original_frontmost
            client.ax = BrokenAccessibility()
            await client.capture_once()
            assert client.capture_error is None
            logs = [data["text"] for kind, data in client.events.items if kind == "log"]
            assert any("UIA frontmost unavailable" in text for text in logs)
            assert any("UIA elements unavailable" in text for text in logs)
        finally:
            await client.close()

    asyncio.run(run())


def test_stop_releases_held_input_and_rejects_queued_old_epoch(tmp_path):
    async def run():
        posted = []
        c = make_client(tmp_path, backend_factory=lambda _: SimpleNamespace(post=posted.append))
        try:
            await c.open(dict(mode="drive", drive_consent=True, speech=False), control=False)
            assert (await c.execute(command(c, "hold control")))["ok"]
            assert c.executor.held.keys == ["control"]
            epoch = c.epoch
            await c.session.stop()
            assert c.executor.held.keys == []
            assert [e.kind for e in posted] == ["key_down", "key_up"]
            await c.capture_once()
            c.rearm()
            assert (await c.execute(command(c, 'type "old"'), epoch=epoch))["error"] == "interrupted"
            assert len(posted) == 2
        finally:
            await c.close()
    asyncio.run(run())


def test_rearm_refresh_task_is_cancelled_and_joined_on_close(tmp_path):
    async def run():
        c = make_client(tmp_path)
        entered = asyncio.Event()
        refreshes = []

        async def blocked_capture():
            refreshes.append(asyncio.current_task())
            entered.set()
            await asyncio.Future()

        try:
            await c.open(dict(mode="dry-run", speech=False), control=False)
            c.capture_once = blocked_capture
            c.session.fresh_after = c.session.clock.now()
            c.rearm()
            await entered.wait()
            c.session.fresh_after = c.session.clock.now()
            c.rearm()
            for _ in range(10):
                if len(refreshes) == 2:
                    break
                await asyncio.sleep(0)
            assert len(refreshes) == 2
            await entered.wait()

            await c.close()

            assert all(task.done() and task.cancelled() for task in refreshes)
        finally:
            if not c.closed:
                await c.close()
            pending = [task for task in refreshes if not task.done()]
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)

    asyncio.run(run())


def test_mcp_uses_the_same_session_and_confirm_id_is_not_interchangeable(tmp_path):
    async def run():
        c = make_client(tmp_path)
        try:
            await c.open(dict(mode="dry-run", speech=False), control=False)
            assert next(iter(c.hub.sessions)) is c.session
            c.session.tasks.add("Visible in desktop and MCP")
            assert (await next(iter(c.hub.sessions)).call("tasks"))[0]["title"] == "Visible in desktop and MCP"
            answer = asyncio.get_running_loop().create_future()
            c.session.pending["owned-confirm"] = answer
            await c.handle(dict(type="confirm", id="other", approved=True))
            assert not answer.done()
            await c.handle(dict(type="confirm", id="owned-confirm", approved=False))
            assert answer.result() is False
            await c.session.call("set_mode", mode="guide")
            assert any(kind == "mode" and data["mode"] == "guide" for kind, data in c.events.items)
        finally:
            await c.close()
    asyncio.run(run())


def test_protocol_batch_frame_sequence_is_inherited_only_when_command_has_none():
    from freefall.windows_session import _commands_with_frame_seq

    event = dict(type="computer.commands", data=dict(frame_seq=12, cmds=[
        {"cmd_id": "a"}, {"cmd_id": "b", "seq": 11},
        {"cmd_id": "c", "frame_seq": 10}, "malformed",
    ]))
    assert _commands_with_frame_seq(event) == [
        {"cmd_id": "a", "frame_seq": 12},
        {"cmd_id": "b", "seq": 11},
        {"cmd_id": "c", "frame_seq": 10},
    ]


def test_desktop_ipc_rejects_non_string_message_type(tmp_path):
    async def run():
        c = make_client(tmp_path)
        try:
            with pytest.raises(ValueError, match="Invalid desktop message"):
                await c.handle({"type": []})
        finally:
            await c.close()

    asyncio.run(run())


def test_real_brain_roundtrip_over_native_transport_is_offline(tmp_path):
    async def run():
        c = make_client(tmp_path)
        try:
            await c.open(dict(mode="dry-run", speech=False), control=False)
            await c.session.start("Show a demonstration", provider="fake:demo")
            await asyncio.wait_for(c.session.job, 15)
            assert c.session.tasks.list()[0].status == "done"
            assert any(kind == "step" for kind, _ in c.events.items)
            assert any(kind == "protocol" and data["event"]["type"] == "task.updated" for kind, data in c.events.items)
        finally:
            await c.close()
    asyncio.run(run())


@pytest.mark.skipif(sys.platform != "win32", reason="needs Win32 and UI Automation")
def test_native_private_capture_uia_and_brain_share_one_target(tmp_path):
    """Real PrintWindow + UIA + protocol ACK, only against a window we own."""
    path = Path(__file__).parent / "fixtures" / "windows_fixture.py"
    spec = importlib.util.spec_from_file_location("_session_native_fixture", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    fixture = module.NativeFixture().start()

    async def run():
        cfg = Config(provider="fake:demo", decider="local", data_dir=str(tmp_path), fps=0.2)
        client = WindowsSession(cfg, Events(), monitor_factory=Monitor)
        try:
            await client.open(dict(mode="background", capture="app", target=os.getpid(), speech=False), control=False)
            table = client.session.elements.latest
            logs = [data["text"] for kind, data in client.events.items if kind == "log"]
            assert table is not None and table.elements, logs
            assert "hunter2" not in json.dumps(list(table.elements.values()))
            name_field = next(n for n, el in table.elements.items() if el.get("id") == "102")
            await client.session.call("act", lines=[f'type #{name_field} " Windows"'])
            assert fixture.edit_text() == "Jev Windows"
            assert client.capture.private and client.capture.target == client.target
            button = next(n for n, el in table.elements.items() if el.get("id") == "101")
            await client.session.call("act", lines=[f"press #{button}"])
            assert fixture.wait_for_clicks(1)
            assert client.executor is None  # no global input backend was made
        finally:
            await client.close()

    try:
        asyncio.run(run())
    finally:
        fixture.stop()
