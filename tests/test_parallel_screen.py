"""The parallel screen (server/parallel.py), with a stand-in for Agent Screen."""

import asyncio
import io
import json
import os
import plistlib
import sys
import threading
import time
from concurrent.futures import Future

import pytest
from PIL import Image

from test_server import APP_OWNER_TOKEN, frame, send, until
from websockets.exceptions import ConnectionClosed
from ws_test_server import owner_fields, socket_dir, ws_endpoint

from freefall.act.events import HeldState
from freefall.act.mapping import Mapping
from freefall.clock import SessionClock
from freefall.commands import parse_line
from freefall.config import Config
from freefall.decide.fake import FakeDecider
from freefall.providers.fake import FakeProvider
from freefall.server import Hub, parallel
from freefall.server.session import HEADER, IDLE_FPS, Session
from freefall.server.parallel import ParallelScreens, ScreenError, ScreenExecutor, launch, translate
from freefall.types import DisplayGeometry, Frame


class FakeScreen:
    id, url = 9, "http://127.0.0.1:1/d/x"
    geometry = DisplayGeometry(9, 0.0, 0.0, 320, 200, 1.0, False)

    def __init__(self):
        self.ended = False
        self.calls = []
        self.error = None
        self.hold = None  # a Future the next input waits for
        self.shade = 0
        self.blind = False
        self.answers = []  # to request_help and wait_for_control

    def call(self, tool, **args):
        assert (tool, args) == ("computer", {"display_id": 9, "action": "screenshot"})
        if self.blind:
            raise ScreenError("locked")
        buf = io.BytesIO()
        Image.new("RGB", (320, 200), (self.shade, 0, 200)).save(buf, "PNG")
        return "", buf.getvalue()

    def submit(self, tool, display_id, **args):
        self.calls.append((tool, args))
        self.shade = (self.shade + 60) % 256  # the screen reacts
        if self.hold is not None:
            return self.hold
        done = Future()
        if self.answers and tool in ("request_help", "wait_for_control"):
            done.set_result((self.answers.pop(0), None))
        elif self.error:
            done.set_exception(ScreenError(self.error))
        else:
            done.set_result(("Done", None))
        return done

    def computer(self, **args):
        return self.submit("computer", 9, **args)

    def withdraw(self):
        self.calls.append(("withdraw", {}))

    def close(self):
        self.closed = True


class Planner(FakeProvider):
    lines = ()
    runs = None  # the lines of each turn, when they differ

    async def stream(self, *a, **kw):
        self.sent = str((a, kw))
        for line in self.runs.pop(0) if self.runs else self.lines:
            yield line + "\n"


@pytest.fixture
def setup(monkeypatch, tmp_path):
    made = []

    def make():
        made.append(FakeScreen())
        return made[-1]

    hub = Hub(Config(provider="fake", decider="fake", stt="fake:search", fps=30), owner_token=APP_OWNER_TOKEN)
    hub.screens = ParallelScreens(make)
    planner = Planner()
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)
    monkeypatch.setattr("freefall.server.session.scripted", lambda _: False)
    monkeypatch.setattr("freefall.safety.acting.lock_path", lambda: tmp_path / "acting.lock")
    return hub, planner, made


def run(hub, body, **create):
    async def go():
        with socket_dir() as tmp:
            async with ws_endpoint(hub.websocket, tmp + "/ws") as connect_to:

                async def connect():
                    ws = await connect_to("ws://localhost/v1/session")
                    data = dict(mode="background", modes=["dry-run", "background"], parallel_screen=True)
                    await send(ws, "session.create", **(owner_fields() | data | create))
                    await until(ws, "session.created")
                    return ws

                await body(connect)

    asyncio.run(go())


def session(hub):
    return next(iter(hub.sessions))


def test_a_spoken_task_runs_on_the_parallel_screen_and_never_reaches_the_client(setup):
    hub, planner, made = setup
    planner.lines = ['open "Notes"', "click 10 20", 'type "hi"', 'done "ok"']

    async def body(connect):
        ws = await connect()
        assert (await until(ws, "parallel.screen"))["url"] == FakeScreen.url
        await ws.send(HEADER.pack(2, 0, 1) + b"\x00\x10\x00\xf0" * 40)
        await send(ws, "input.audio.end")
        await until(ws, "task.updated", title="search", state="done")  # until() fails on computer.commands

    run(hub, body)
    assert made[0].calls == [
        ("launch_app", {"app": "Notes"}),
        ("computer", {"action": "left_click", "coordinate": [10.5, 20.5]}),
        ("computer", {"action": "type", "text": "hi"}),
    ]


def test_the_users_own_screen_is_ignored(setup):
    hub, _, _ = setup

    async def body(connect):
        ws = await connect()
        await until(ws, "parallel.screen")
        await ws.send(frame(seq=900))
        await send(ws, "client.state", frontmost_app="Bank", held=["cmd"])
        await send(ws, "input.text.append", text="scroll down", pointer={"x": 1, "y": 1})
        await until(ws, "task.updated", state="done")
        s = session(hub)
        assert s.state == {}
        assert all((f.width, f.height) == (320, 200) and f.seq < 900 for f in s.ring.latest(99))

    run(hub, body)


def test_switching_back_reuses_the_screen_and_a_closed_one_is_replaced(setup):
    hub, planner, made = setup
    planner.lines = ['done "ok"']

    async def body(connect):
        for _ in range(3):
            ws = await connect()
            await until(ws, "parallel.screen")
            await ws.close()
        assert len(made) == 1
        ws = await connect()
        await until(ws, "parallel.screen")
        made[0].ended = True
        await send(ws, "input.text.append", text="write a note")
        await until(ws, "parallel.screen")
        await until(ws, "task.updated", state="done")
        assert len(made) == 2 and made[0].closed

    run(hub, body)


def test_stop_ends_a_running_action(setup):
    hub, planner, made = setup
    planner.lines = ["click 10 20", "click 30 40", 'done "ok"']

    async def body(connect):
        ws = await connect()
        await until(ws, "parallel.screen")
        made[0].hold = Future()
        await send(ws, "input.text.append", text="write a note")
        async with asyncio.timeout(3):
            while not made[0].calls:
                await asyncio.sleep(0.01)
        await send(ws, "computer.input.nack", scope="escape")
        await until(ws, "task.updated", state="stopped")

    run(hub, body)
    assert [tool for tool, _ in made[0].calls] == ["computer", "withdraw"]


def test_a_held_key_lasts_until_the_next_line(setup):
    hub, planner, made = setup
    planner.lines = ["hold shift", "click 10 20", "release all", 'done "ok"']

    async def body(connect):
        ws = await connect()
        await until(ws, "parallel.screen")
        await send(ws, "input.text.append", text="write a note")
        await until(ws, "task.updated", state="done")

    run(hub, body)
    assert made[0].calls == [("computer", {"action": "left_click", "coordinate": [10.5, 20.5], "text": "shift"})]


def test_closing_while_the_screen_opens_leaves_no_capture(setup):
    hub, _, made = setup
    started = threading.Event()
    make = hub.screens.make
    hub.screens.make = lambda: (started.set(), time.sleep(0.3), make())[-1]

    async def body(connect):
        ws = await connect()
        await asyncio.to_thread(started.wait)
        await ws.close()
        await asyncio.sleep(0.6)
        assert not [t for t in threading.enumerate() if "capture" in t.name.lower()]

    run(hub, body)


def test_nothing_is_done_on_an_old_picture(setup):
    hub, planner, made = setup
    planner.lines = ["wait 2500", "click 10 20", 'done "ok"']
    said = []

    async def body(connect):
        ws = await connect()
        await until(ws, "parallel.screen")
        await send(ws, "input.text.append", text="write a note")
        await until(ws, "task.updated", state="active")
        await asyncio.sleep(0.5)
        made[0].blind = True
        async with asyncio.timeout(12):  # it waits 5 s for a picture
            while (ev := json.loads(await ws.recv()))["data"].get("state") != "stopped":
                said.append(str(ev["data"]))

    run(hub, body)
    assert not [c for c in made[0].calls if c[0] == "computer"]
    assert "No picture from the parallel screen" in "".join(said)


def test_a_click_is_not_made_on_a_screen_that_changed_while_no_picture_came(setup):
    hub, planner, made = setup
    planner.lines = ["wait 2500", "click 10 20", 'done "ok"']

    async def body(connect):
        ws = await connect()
        await until(ws, "parallel.screen")
        await send(ws, "input.text.append", text="write a note")
        await until(ws, "task.updated", state="active")
        await asyncio.sleep(0.5)
        made[0].blind = True
        await asyncio.sleep(3)
        made[0].shade = 250
        made[0].blind = False
        await asyncio.sleep(1)
        assert not [c for c in made[0].calls if c[0] == "computer"]

    run(hub, body)


WAITING = '{"control":"user","note":"not answered yet"}'


def help_calls(screen):
    return [(tool, {k: v for k, v in args.items() if k != "timeout_seconds"}) for tool, args in screen.calls]


def test_it_asks_the_user_to_step_in_and_goes_on_with_the_task(setup, monkeypatch):
    hub, planner, made = setup
    planner.runs = [['say "Enter the code to sign in."'], ["click 10 20", 'done "ok"']]
    brains, brain = [], Session.brain
    monkeypatch.setattr(Session, "brain", lambda self, *a, **kw: brains.append(brain(self, *a, **kw)) or brains[-1])

    async def body(connect):
        ws = await connect()
        await until(ws, "parallel.screen")
        made[0].answers = [WAITING, '{"control":"agent","outcome":"tookOver"}']
        await send(ws, "input.text.append", text="write a note")
        await until(ws, "computer.label.updated", label="Waiting for you")
        await until(ws, "task.updated", state="done")

    run(hub, body)
    assert help_calls(made[0]) == [
        ("request_help", {"reason": "Enter the code to sign in."}),
        ("wait_for_control", {}),
        ("computer", {"action": "left_click", "coordinate": [10.5, 20.5]}),
    ]
    assert "tookOver" in planner.sent
    assert any("tookOver" in h for h in brains[-1].private_hints)  # the answer stays out of the run log


def test_pictures_slow_down_while_no_task_looks_at_them(setup):
    hub, _, _ = setup

    async def body(connect):
        ws = await connect()
        await until(ws, "parallel.screen")
        s = session(hub)
        assert s.capture.fps == IDLE_FPS
        await s.label("Working")
        assert s.capture.fps == 30
        await s.label("Waiting for you")
        assert s.capture.fps == IDLE_FPS

    run(hub, body)


@pytest.mark.parametrize("how", ["timeout", "stop"])
def test_a_question_nobody_answers_is_taken_back(setup, monkeypatch, how):
    hub, planner, made = setup
    planner.lines = ['say "Enter the code to sign in."']
    monkeypatch.setattr(parallel, "HELP_TIMEOUT_S", 1.5 if how == "timeout" else 600)

    async def body(connect):
        ws = await connect()
        await until(ws, "parallel.screen")
        made[0].answers = [WAITING] * 9
        await send(ws, "input.text.append", text="write a note")
        await until(ws, "computer.label.updated", label="Waiting for you")
        if how == "stop":
            await send(ws, "computer.input.nack", scope="escape")
        await until(ws, "task.updated", state="done" if how == "timeout" else "stopped")

    run(hub, body)
    assert ("request_help", {"withdraw": True}) in help_calls(made[0])


def test_a_key_held_by_one_act_is_let_go_before_the_next(setup, monkeypatch):
    hub, _, made = setup
    monkeypatch.setattr("freefall.server.session.get_decider", lambda *_: FakeDecider())

    async def body(connect):
        ws = await connect()
        await until(ws, "parallel.screen")
        s = session(hub)
        await s.call("act", lines=["hold cmd"])
        await asyncio.wait_for(s.call("act", lines=["press delete"]), 5)

    run(hub, body)
    assert made[0].calls == [("computer", {"action": "key", "text": "BackSpace"})]


def test_an_instant_command_that_cannot_run_there_says_so(setup):
    hub, _, _ = setup

    async def body(connect):
        ws = await connect()
        await until(ws, "parallel.screen")
        await send(ws, "input.text.append", text="undo")
        while (ev := json.loads(await ws.recv()))["type"] != "error":
            pass
        assert ev["data"]["message"].endswith("that does not work on the parallel screen")

    run(hub, body)


def test_live_is_refused(setup):
    hub, _, _ = setup

    async def body(connect):
        ws = await connect()
        await send(ws, "live.start")
        assert (await until(ws, "live.state"))["on"] is False

    run(hub, body)


def test_a_dry_run_releases_nothing_on_the_screen():
    screen = FakeScreen()
    hands = ScreenExecutor(screen, SessionClock(), live=False)
    hands.held.button = "left"
    hands.release_all()
    assert screen.calls == []


def test_a_held_button_is_let_go_where_it_went_down():
    screen = FakeScreen()
    hands = ScreenExecutor(screen, SessionClock(), live=True)
    shot = Frame(b"", 320, 200, 0.0, display=screen.geometry)

    async def body():
        for line in ("move 10 20", "hold mouse", "move 30 40"):
            assert (await hands.execute(parse_line(line), shot)).error is None

    asyncio.run(body())
    screen.error = "busy"
    assert asyncio.run(hands.execute(parse_line("release mouse"), shot)).error == "busy"
    assert screen.calls[-1] == ("computer", {"action": "left_mouse_up", "coordinate": [10.5, 20.5]})


def test_risky_actions_still_ask(setup, monkeypatch):
    hub, planner, made = setup
    planner.lines = ["press cmd+delete", 'done "ok"']
    monkeypatch.setattr("freefall.server.session.get_decider", lambda *_: FakeDecider())

    async def body(connect):
        ws = await connect()
        await until(ws, "parallel.screen")
        await send(ws, "input.text.append", text="write a note")
        ask = await until(ws, "confirm.request")
        assert made[0].calls == []
        await send(ws, "confirm.reply", confirm_id=ask["confirm_id"], approved=False)
        await until(ws, "computer.label.updated", label="Listening")

    run(hub, body)
    assert made[0].calls == []


def test_a_missing_agent_screen_is_reported(setup, monkeypatch):
    hub, _, _ = setup
    monkeypatch.setattr("freefall.server.parallel.AGENT_SCREEN", type("P", (), {"exists": lambda _: False})())
    hub.screens = ParallelScreens()

    async def body(connect):
        ws = await connect()
        assert "agentscreen.app" in (await until(ws, "error", code="parallel_screen"))["message"]

    run(hub, body)


@pytest.mark.parametrize("mode", ["drive", "guide"])
def test_only_background_and_dry_run(setup, mode):
    hub, _, made = setup

    async def body(connect):
        with pytest.raises(ConnectionClosed):
            await connect()

    run(hub, body, mode=mode, modes=["dry-run", mode], drive_consent=True)
    assert made == []


def test_translate():
    mapping, held = Mapping(1280, 800, 0, 0, 1280, 800), HeldState()

    def t(line):
        return translate(parse_line(line), mapping, held)

    at = [10.5, 20.5]
    assert t("click 10 20") == [{"action": "left_click", "coordinate": at}]
    assert t("double 10 20")[0]["action"] == "double_click"
    assert t("drag 10 20 30 40") == [{"action": "left_click_drag", "start_coordinate": at, "coordinate": [30.5, 40.5]}]
    assert t("scroll 10 20 0 120") == [
        {"action": "scroll", "coordinate": at, "scroll_direction": "down", "scroll_amount": 3}
    ]
    assert "".join(c["text"] for c in t(f'type "{"ab" * 130}"')) == "ab" * 130
    assert t("press cmd+a") == [{"action": "key", "text": "cmd+a"}]
    assert t("hold shift") == [] and t("click 10 20")[0]["text"] == "shift"
    assert t("release all") == [] and not held.keys
    for line in ("click 10 20 right x2", "press cmd+v", "press volumeup", "hold a", "copy 0 0 20 20"):
        with pytest.raises(ValueError):
            t(line)


def test_links_open_in_the_separate_browser():
    assert launch("https://example.com") == {"app": "Google Chrome", "open": "https://example.com"}
    assert launch("Notes") == {"app": "Notes"}
    with pytest.raises(ValueError):
        launch("mailto:a@example.com")


def test_a_spoken_app_name_finds_the_installed_app(tmp_path, monkeypatch):
    monkeypatch.setattr(parallel, "APP_DIRS", (str(tmp_path),))
    for app, short in (("Google Chrome", "Chrome"), ("TextEdit", "TextEdit")):
        (tmp_path / f"{app}.app/Contents").mkdir(parents=True)
        (tmp_path / f"{app}.app/Contents/Info.plist").write_bytes(plistlib.dumps({"CFBundleName": short}))
    (tmp_path / "Broken.app/Contents").mkdir(parents=True)
    (tmp_path / "Broken.app/Contents/Info.plist").write_bytes(b"<?xml version='1.0'?><plist><dict>")
    for said, app in (("Chrome", "Google Chrome"), ("text edit", "TextEdit"), ("Slack", "Slack")):
        assert launch(said) == {"app": app}


# A stand-in for Agent Screen's MCP server: it logs every message, answers
# create_display, never answers a screenshot and dies on launch_app.
STUB = """
import json, os, sys
open(sys.argv[1] + ".pid", "w").write(str(os.getpid()))
if sys.argv[2] == "exit":
    sys.exit()
log = open(sys.argv[1], "a", buffering=1)
for line in sys.stdin:
    log.write(line)
    m = json.loads(line)
    if "id" not in m or sys.argv[2] == "mute":
        continue
    tool = m.get("params", {}).get("name")
    if tool == "launch_app":
        sys.exit()
    if tool == "computer":
        continue
    if m["method"] == "initialize":
        result = dict(protocolVersion=m["params"]["protocolVersion"], capabilities={}, serverInfo=dict(name="x", version="1"))
    elif m["method"] == "tools/list":
        result = dict(tools=[])
    else:
        info = dict(display_id=9, preview_url="http://127.0.0.1:1/d/x", width=320, height=200, scale=1)
        result = dict(content=[dict(type="text", text=json.dumps(info))])
    print(json.dumps(dict(jsonrpc="2.0", id=m["id"], result=result)), flush=True)
"""


@pytest.fixture
def stub(monkeypatch, tmp_path):
    (tmp_path / "stub.py").write_text(STUB)
    log = tmp_path / "log"
    log.touch()

    def use(how="answer"):
        exe = tmp_path / how
        exe.write_text(f"#!/bin/sh\nexec '{sys.executable}' '{tmp_path}/stub.py' '{log}' {how}\n")
        exe.chmod(0o755)
        monkeypatch.setattr("freefall.server.parallel.AGENT_SCREEN", exe)
        return lambda: [json.loads(line) for line in log.read_text().splitlines()]

    return use


def agent_screen_threads():
    return [t for t in threading.enumerate() if t.name == "agent-screen"]


def eventually(ok):
    end = time.monotonic() + 5
    while not ok():
        assert time.monotonic() < end
        time.sleep(0.02)


posix = pytest.mark.skipif(sys.platform == "win32", reason="Agent Screen runs on macOS")


@posix
def test_a_stopped_action_is_called_off_in_agent_screen(stub):
    sent = stub()
    screen = ParallelScreens().get()
    pending = screen.computer(action="left_click", coordinate=[1, 1])
    eventually(lambda: sent()[-1].get("params", {}).get("name") == "computer")
    click = sent()[-1]["id"]
    pending.cancel()
    screen.withdraw()
    eventually(
        lambda: any(m["method"] == "notifications/cancelled" and m["params"]["requestId"] == click for m in sent())
    )
    eventually(lambda: any(m.get("params", {}).get("arguments") == {"display_id": 9, "action": "done"} for m in sent()))
    screen.close()
    eventually(lambda: not agent_screen_threads())


@posix
def test_a_dead_agent_screen_is_replaced(stub):
    stub()
    screens = ParallelScreens()
    first = screens.get()
    with pytest.raises(ScreenError):
        first.call("launch_app", app="Notes")
    second = screens.get()
    assert second is not first
    second.close()
    eventually(lambda: not agent_screen_threads())


@posix
def test_an_agent_screen_that_never_answers_is_given_up(stub, monkeypatch, tmp_path):
    stub("mute")
    monkeypatch.setattr("freefall.server.parallel.START_TIMEOUT_S", 0.5)
    with pytest.raises(ScreenError, match="did not answer"):
        ParallelScreens().get()
    eventually(lambda: not agent_screen_threads())
    with pytest.raises(ProcessLookupError):
        os.kill(int((tmp_path / "log.pid").read_text()), 0)


@posix
def test_an_agent_screen_that_exits_at_once_is_explained(stub):
    stub("exit")
    with pytest.raises(ScreenError, match="did not start"):
        ParallelScreens().get()
