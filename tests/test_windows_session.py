"""Native desktop protocol, mode/privacy gates and cleanup with owned fixtures."""
import asyncio
import importlib.util
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace
import sys

import pytest
from PIL import Image

from freefall.config import Config
from freefall.types import DisplayGeometry
from freefall.windows_session import WindowsSession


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


class Accessibility:
    def __init__(self):
        self.actions = []

    def elements(self, *args):
        return [dict(n=1, role="AXButton", title="Owned button", x=10, y=8, w=30, h=20)]

    def background(self, target, cmd, region, size):
        self.actions.append((target, cmd.verb, list(region), list(size)))
        return dict(ok=True, via="test-uia")

    def act(self, target, element, verb, text):
        self.actions.append((target, verb, element, text))
        return dict(ok=True)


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


def command(client, line, **extra):
    return dict(cmd_id="owned-command", line=line, frame_seq=client.session.ring.seq,
        mode=client.session.mode, **extra)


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
            assert table is not None and table.elements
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
