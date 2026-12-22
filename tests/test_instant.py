"""Instant commands: matched before any model call, run through the safety
gate and the session's mode. No TCP, no model, no key, no real input."""

import asyncio
import json
import socket
import statistics
import sys
import time
from contextlib import asynccontextmanager
from io import BytesIO

import pytest
from PIL import Image

from freefall import instant
from freefall.commands import Command, Rejected, parse_line
from freefall.config import Config
from freefall.safety.gate import SafetyGate
from freefall.server import Hub
from freefall.server.session import HEADER
from brain_host import as_brain_host
from ws_test_server import APP_OWNER_TOKEN, owner_fields, socket_dir, ws_connection


# ------------------------------------------------------------------ grammar
@pytest.mark.parametrize(
    "text, kind, extra",
    [
        ("向下滚动。", "scroll", dict(dy=360)),
        ("向上翻页", "scroll", dict(pages=-1.0)),
        ("下一个标签页", "press", dict(keys=("control", "tab"))),
        ("scroll down", "scroll", dict(dy=360)),
        ("Scroll up 5", "scroll", dict(dy=-600)),
        ("scroll down by 2 notches", "scroll", dict(dy=240)),
        ("scroll down a bit", "scroll", dict(dy=120)),
        ("scroll up a lot", "scroll", dict(dy=-960)),
        ("please scroll down.", "scroll", dict(dy=360)),
        ("Scroll down a full page", "scroll", dict(pages=1.0, dy=0)),
        ("scroll down a page", "scroll", dict(pages=1.0)),
        ("scroll up one whole screen", "scroll", dict(pages=-1.0)),
        ("scroll down 2 pages", "scroll", dict(pages=2.0)),
        ("scroll down three pages", "scroll", dict(pages=3.0)),
        ("scroll up half a page", "scroll", dict(pages=-0.5)),
        ("page down", "scroll", dict(pages=1.0)),
        ("Page up.", "scroll", dict(pages=-1.0)),
        ("Another page, please", "scroll", dict(pages=1.0)),
        ("one more page", "scroll", dict(pages=1.0)),
        ("next tab", "press", dict(keys=("control", "tab"))),
        ("go to the previous tab", "press", dict(keys=("control", "shift", "tab"))),
        ("zoom in", "press", dict(keys=("cmd", "="))),
        ("zoom out", "press", dict(keys=("cmd", "-"))),
        ("press cmd+t", "press", dict(keys=("cmd", "t"))),
        # Any whitespace after the verb, not just a literal space (#422):
        # pasted text with a tab or nonbreaking space is still this command.
        ("press\tcmd+t", "press", dict(keys=("cmd", "t"))),
        ("press\u00a0cmd+t", "press", dict(keys=("cmd", "t"))),
        ("press command shift t", "press", dict(keys=("cmd", "shift", "t"))),
        ("press return", "press", dict(keys=("return",))),
        ("click", "click", dict(count=1, button="left")),
        ("double click", "click", dict(count=2)),
        ("double\tclick", "click", dict(count=2)),
        ("right-click here", "click", dict(button="right")),
        ("right\u00a0click", "click", dict(button="right")),
        # A run of whitespace between the modifier and "click" is still that
        # click (#422): pasted text often carries tabs, double spaces or
        # nonbreaking spaces, and none of them may downgrade the action.
        ("double  click", "click", dict(count=2)),
        ("right  click", "click", dict(button="right")),
        ("double\u00a0\u00a0click", "click", dict(count=2)),
        ("right \t click", "click", dict(button="right")),
        ("double \u00a0 click", "click", dict(count=2)),
        ("right\u2003click", "click", dict(button="right")),
        ("type hello world", "type", dict(text="hello world")),
        ('type "see you at 5, ok"', "type", dict(text="see you at 5, ok")),
        ("type\thello", "type", dict(text="hello")),
        ("type\u00a0hello", "type", dict(text="hello")),
        ("open Safari", "open", dict(text="Safari")),
        ("open\tSafari", "open", dict(text="Safari")),
        ("open\u00a0Safari", "open", dict(text="Safari")),
        ("open the Downloads folder", "open", dict(text="Downloads")),
        ("open System Settings", "open", dict(text="System Settings")),
        ("open ~/Projects", "open", dict(text="~/Projects")),
    ],
)
def test_grammar_matches(text, kind, extra):
    m = instant.match(text, platform="macos")  # cmd zoom; ctrl off macOS (test_platform.py)
    assert m is not None and m.kind == kind
    for k, v in extra.items():
        assert getattr(m, k) == v


@pytest.mark.parametrize(
    "text",
    [
        "find the cheapest flight to Lisbon",
        "open settings and turn on dark mode",
        "open the file in Preview",
        "type a reply to Anna",
        "type thanks, see you then",
        "press the blue button",
        "scroll down and click buy",
        "scroll down 500",
        "click the Send button",
        "again",  # no scroll yet
        "a little more",
        "",
        "   ",
        "type",
        "open",
    ],
)
def test_everything_else_goes_to_the_model(text):
    assert instant.match(text) is None


@pytest.mark.parametrize("gap", [" \t\u00a0", " " * 600], ids=["mixed", "padded"])
def test_strip_only_the_separators_of_trailing_words(gap):
    assert instant.match(f"open my Rain  Notes{gap}APP,{gap}Please.!") == instant.Intent("open", text="Rain  Notes")
    assert instant.match(f"open the Downloads{gap}folder{gap}application") == instant.Intent("open", text="Downloads")
    assert instant.match(f"press the ctrl+t{gap}keys{gap}please") == instant.Intent("press", keys=("control", "t"))
    assert instant.match(f'type "hello  there"{gap}please') == instant.Intent("type", text="hello  there")
    assert instant.match(f"scroll down,,{gap}please!") is None


def test_padded_requests_match_or_fall_through_promptly():
    # Pasted columns can contain long runs of spaces. As in the safety
    # timing test, take the best of three to tolerate a busy runner.
    gap = " " * 1900
    elapsed = []
    for _ in range(3):
        start = time.perf_counter()
        assert instant.match(f'type "A{gap}B"') == instant.Intent("type", text=f"A{gap}B")
        assert instant.match(f"press ctrl{gap}t") == instant.Intent("press", keys=("control", "t"))
        assert instant.match(f"open Downloads{gap}folder") == instant.Intent("open", text="Downloads")
        assert instant.match(f"open Notes{gap}and type hello") is None
        assert instant.match(f"scroll down,{gap}please continue") is None
        elapsed.append(time.perf_counter() - start)
    assert min(elapsed) < 0.05, elapsed


@pytest.mark.parametrize(
    "text,dy",
    [
        ("scroll down 2 lines", 80),
        ("scroll up 3 lines", -120),
        ("scroll down 1 line", 40),
        ("scroll down 1 Line", 40),
        ("scroll down by 2 lines", 80),
        ("Scroll Down 2 Lines", 80),
        ("scroll down 2", 240),
        ("scroll down 2 notches", 240),
    ],
)
def test_scroll_units(text, dy):
    intent = instant.match(text)
    assert intent == instant.Intent("scroll", dy=dy)
    assert instant.plan(intent, 200, 100) == [f"scroll 100 50 0 {dy}"]


@pytest.mark.parametrize("text", ["scroll down 1 lıne", "scroll down 2 lınes"])
def test_scroll_units_with_dotless_i_fall_through(text):
    assert instant.match(text) is None


def test_again_and_a_little_more_only_within_15_s_of_a_scroll():
    last = (100.0, 0, 360)
    again = instant.match("again", last_scroll=last, now=114.9)
    assert again.kind == "repeat" and again.scale == 1.0
    more = instant.match("a little more", last_scroll=last, now=101)
    assert more.kind == "repeat" and more.scale == 0.5
    assert instant.plan(more, 200, 100) == ["scroll 100 50 0 180"]
    assert instant.plan(again, 200, 100) == ["scroll 100 50 0 360"]
    assert instant.match("again", last_scroll=last, now=115.1) is None
    assert instant.match("keep going", last_scroll=(0, 0, -120), now=3).dy == -120
    # Half of a one-line scroll is still one line, same direction.
    assert instant.plan(instant.match("a bit more", last_scroll=(0, 0, -40), now=1), 10, 10) == ["scroll 5 5 0 -40"]


def test_a_page_is_most_of_the_frame_height_and_another_page_repeats_it():
    """Demo parity: "Scroll down a full page" then "Another page, please" run
    with no model call, so they fit a 3 to 4 second budget."""
    page = instant.match("Scroll down a full page")
    assert instant.plan(page, 1280, 800) == ["scroll 640 400 0 680"]  # 85% of 800
    assert instant.plan(instant.match("scroll up 2 pages"), 1280, 800) == ["scroll 640 400 0 -1360"]
    assert instant.plan(instant.match("scroll down half a page"), 1280, 800, (10, 20)) == ["scroll 10 20 0 340"]
    # Within 15 s of a scroll, "another page" repeats that scroll, direction included.
    up = instant.match("Another page, please", last_scroll=(100.0, 0, -680), now=105.0)
    assert up.kind == "repeat" and instant.plan(up, 1280, 800) == ["scroll 640 400 0 -680"]
    # Later than that, or with no scroll before, it is one page down.
    late = instant.match("another page", last_scroll=(100.0, 0, -680), now=130.0)
    assert late.kind == "scroll" and late.pages == 1.0
    assert instant.match("another one", last_scroll=(100.0, 0, 680), now=101.0).kind == "repeat"
    # Not page scrolls: these still go to the model.
    for text in (
        "another",
        "another one",
        "scroll down 40 pages",
        "scroll down a page and click the link",
        "go to the next page of results",
        "another tab",
    ):
        assert instant.match(text) is None, text


def test_plan_lines_parse_and_pass_through_the_gate():
    lines = []
    for text in ["scroll down", "next tab", "zoom in", "press cmd+t", "type hi", "open Safari"]:
        lines += instant.plan(instant.match(text, platform="macos"), 640, 400)
    assert lines == [
        "scroll 320 200 0 360",
        "press control+tab",
        "press cmd+=",
        "press cmd+t",
        'type "hi"',
        'open "Safari"',
    ]
    for line in lines:
        assert isinstance(parse_line(line, width=640, height=400), Command)
    # The click needs the pointer; outside the frame it is refused.
    click = instant.match("click")
    assert instant.plan(click, 640, 400, (10, 20)) == ["click 10 20"]
    assert instant.plan(instant.match("right click"), 640, 400, (10, 20)) == ["click 10 20 right"]
    assert instant.plan(instant.match("double click"), 640, 400, (10, 20)) == ["double 10 20"]
    with pytest.raises(instant.InstantError):
        instant.plan(click, 640, 400, None)
    with pytest.raises(instant.InstantError):
        instant.plan(click, 640, 400, (700, 20))
    # Scrolls land at the pointer when it is over the frame.
    assert instant.plan(instant.match("scroll up"), 640, 400, (5, 6)) == ["scroll 5 6 0 -360"]


@pytest.mark.parametrize("platform", ["macos", "windows"])
def test_open_is_a_gated_command(monkeypatch, platform):
    # The client's own platform, with its brain on the same machine.
    as_brain_host(monkeypatch, platform)
    gate = SafetyGate(platform=platform)
    cmd = parse_line('open "Safari"')
    assert isinstance(cmd, Command) and cmd.verb == "open" and cmd.args["text"] == "Safari"
    assert isinstance(parse_line('open ""'), Rejected)
    assert gate.needs_risk_check(cmd)
    # Scrolls and the tab and zoom combos are navigation: no risk call.
    for text in ["scroll down", "next tab", "previous tab", "zoom in", "zoom out"]:
        line = instant.plan(instant.match(text, platform=platform), 640, 400)[0]
        assert not gate.needs_risk_check(parse_line(line, width=640, height=400)), line
    # Dangerous text typed instantly is still denied by the gate's rules.
    typed = instant.plan(instant.match('type "sudo rm -rf /"', platform=platform), 10, 10)[0]
    assert asyncio.run(gate.check(parse_line(typed))).action == "deny"


def test_pointer_maps_through_region_or_display():
    class F:
        width, height = 128, 96
        meta = {"display": 7}

    displays = {7: {"id": 7, "width_pt": 64, "height_pt": 48, "scale": 2, "origin": [100, 50]}}
    assert instant.pointer_in_frame(110, 60, F, displays) == (20, 20)
    assert instant.pointer_in_frame(99, 60, F, displays) is None
    assert instant.pointer_in_frame(110, 60, F, {}) is None
    F.meta = {"display": 7, "region": [0, 0, 256, 192]}
    assert instant.pointer_in_frame(128, 96, F, displays) == (64, 48)
    assert instant.pointer_in_frame(float("nan"), 1, F, displays) is None


# ------------------------------------------------------------- session wire
def frame(seq=17):
    buf = BytesIO()
    Image.new("RGB", (128, 96), "white").save(buf, "JPEG")
    return HEADER.pack(1, 0.5, seq) + buf.getvalue()


async def send(ws, kind, **data):
    await ws.send(json.dumps(dict(type=kind, data=data)))


async def until(ws, kind, **fields):
    async with asyncio.timeout(3):
        while True:
            event = json.loads(await ws.recv())
            data = event["data"]
            if event["type"] == kind and fields.items() <= data.items():
                return data


class NoNetwork:
    """Fails and counts any attempt to reach the network (unix sockets pass).

    On Windows only, a connection to a socket this process listens on passes
    too: it never leaves the process, asyncio builds its self-pipe that way
    there, and the test server listens on loopback TCP (ws_test_server).
    The Windows proactor connects with ConnectEx, not socket.connect, so there
    an asyncio connection to an IP literal is not seen by this guard."""

    def __init__(self, monkeypatch):
        self.calls = []
        real_connect = socket.socket.connect
        real_connect_ex = socket.socket.connect_ex
        real_listen = socket.socket.listen
        listening = set()
        me = self

        def listen(sock, *args):
            result = real_listen(sock, *args)
            if sock.family in (socket.AF_INET, socket.AF_INET6):
                listening.add(sock.getsockname()[:2])
            return result

        def leaves_process(sock, address):
            return sock.family in (socket.AF_INET, socket.AF_INET6) and tuple(address[:2]) not in listening

        def connect(sock, address):
            if leaves_process(sock, address):
                me.calls.append(("connect", address))
                raise AssertionError(f"network call to {address}")
            return real_connect(sock, address)

        def connect_ex(sock, address):
            if leaves_process(sock, address):
                me.calls.append(("connect_ex", address))
                raise AssertionError(f"network call to {address}")
            return real_connect_ex(sock, address)

        def getaddrinfo(*args, **kwargs):
            me.calls.append(("getaddrinfo", args[:2]))
            raise AssertionError("DNS lookup")

        def no_model(*args, **kwargs):
            me.calls.append(("model", args[:1]))
            raise AssertionError("a model was built")

        if sys.platform == "win32":
            monkeypatch.setattr(socket.socket, "listen", listen)
        monkeypatch.setattr(socket.socket, "connect", connect)
        monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
        monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
        monkeypatch.setattr("freefall.server.session.get_provider", no_model)


@asynccontextmanager
async def client(mode="dry-run", **cfg):
    # A real provider and decider spec with no key set: instant commands must
    # not need either.
    config = Config(**{"provider": "openai:gpt-6-luna", "decider": "openai:gpt-6-luna", "stt": "fake:search", **cfg})
    hub = Hub(config, owner_token=APP_OWNER_TOKEN)  # the app that started the brain
    with socket_dir() as tmp:
        async with ws_connection(hub.websocket, tmp + "/ws") as ws:
            await send(
                ws,
                "session.create",
                mode=mode,
                modes=["dry-run", "background", "drive"],
                drive_consent=True,
                **owner_fields(),
                displays=[dict(id=7, width_pt=64, height_pt=48, scale=2, origin=[100, 50])],
            )
            await until(ws, "computer.label.updated", label="Listening")
            await ws.send(frame())
            await send(ws, "media.frame.meta", seq=17, display=7)
            s = next(iter(hub.sessions))
            await s.ring.wait_first()
            yield ws, s


async def ack(ws, c, ok=True, error=None):
    r = dict(cmd_id=c["cmd_id"], at=1, ok=ok)
    if error:
        r["error"] = error
    await send(ws, "computer.command.results", results=[r])


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_no_network_passes_only_this_process_listeners_and_only_on_windows(monkeypatch, platform):
    monkeypatch.setattr(sys, "platform", platform)
    net = NoNetwork(monkeypatch)
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        own = server.getsockname()
        blocked = [("127.0.0.1", 9), ("127.0.0.2", own[1])]  # a local model server; same port, other host
        if platform == "win32":
            with socket.socket() as inside:
                inside.connect(own)
        else:
            blocked.insert(0, own)  # macOS and Linux stay as strict as before
        for address in blocked:
            with socket.socket() as outside, pytest.raises(AssertionError, match="network call"):
                outside.connect(address)
    assert net.calls == [("connect", a) for a in blocked]


def test_done_check_scroll_down_text_to_posted_event_under_50_ms_no_network(monkeypatch):
    """Done check: typed "scroll down" -> `computer.commands` posted to the
    client and acknowledged, under 50 ms, with zero network calls."""
    for name in ("OPENAI_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    net = NoNetwork(monkeypatch)
    to_command, to_ack = [], []

    async def run():
        async with client("dry-run") as (ws, s):
            for _ in range(7):
                t0 = time.perf_counter()
                await send(ws, "input.text.append", text="scroll down")
                c = (await until(ws, "computer.commands"))["cmds"][0]
                to_command.append((time.perf_counter() - t0) * 1000)
                assert c["line"] == "scroll 64 48 0 360" and c["mode"] == "dry-run"
                await ack(ws, c)
                report = await until(ws, "clock.report", cmd_id=c["cmd_id"])
                to_ack.append((time.perf_counter() - t0) * 1000)
                assert report["inf"] is not None
                await until(ws, "computer.label.updated", label="Listening")
                await asyncio.wait_for(s.job, 1)

    asyncio.run(run())
    print(
        f"\ninstant scroll: text->posted median {statistics.median(to_command):.1f} ms "
        f"(max {max(to_command):.1f}), text->acknowledged median {statistics.median(to_ack):.1f} ms "
        f"(max {max(to_ack):.1f}), network calls {len(net.calls)}"
    )
    assert net.calls == []
    assert statistics.median(to_command) < 50
    assert statistics.median(to_ack) < 50


def test_instant_runs_through_gate_and_mode(monkeypatch):
    NoNetwork(monkeypatch)

    async def run():
        async with client("background") as (ws, s):
            await send(ws, "input.text.append", text="next tab")
            safety = await until(ws, "computer.safety.finished")
            assert safety["outcome"] == "allow"  # control+tab is a safe navigation combo
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "press control+tab" and c["mode"] == "background"
            await ack(ws, c)
            done = await until(ws, "task.updated", state="done")
            assert done["title"] == "next tab"
            await asyncio.wait_for(s.job, 1)

            # The gate's rules apply: dangerous text is denied, nothing is sent.
            await send(ws, "input.text.append", text='type "sudo rm -rf ~"')
            assert (await until(ws, "computer.safety.finished"))["outcome"] == "block"
            err = await until(ws, "error", code="instant")
            assert "did not run" in err["message"]
            await asyncio.wait_for(s.job, 1)
            assert not any(v == "type" for _, v, _ in s.acted)

    asyncio.run(run())


def test_again_repeats_the_last_scroll_and_click_uses_the_pointer(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    NoNetwork(monkeypatch)

    async def run():
        async with client("drive") as (ws, s):
            await send(ws, "input.text.append", text="scroll down 2", pointer=dict(x=110, y=60))
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "scroll 20 20 0 240" and c["mode"] == "drive"
            await ack(ws, c)
            await asyncio.wait_for(s.job, 1)
            # No pointer with this request (typed): the frame centre.
            await send(ws, "input.text.append", text="a little more")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "scroll 64 48 0 120"
            await ack(ws, c)
            await asyncio.wait_for(s.job, 1)
            # A typed "click" has no pointer: nothing is clicked.
            await send(ws, "input.text.append", text="click")
            assert "pointer" in (await until(ws, "error", code="instant"))["message"]
            await asyncio.wait_for(s.job, 1)
            await send(ws, "input.text.append", text="click", pointer=dict(x=110, y=60))
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "click 20 20" and c["target"] == dict(x=20, y=20, display=7)
            await ack(ws, c)
            await asyncio.wait_for(s.job, 1)
            # Outside the frame: no click, a plain-words error.
            await send(ws, "input.text.append", text="click", pointer=dict(x=10, y=10))
            assert "pointer" in (await until(ws, "error", code="instant"))["message"]
            await asyncio.wait_for(s.job, 1)
            # A client refusal ends the instant task with its reason.
            await send(ws, "input.text.append", text="open Nonexistent App")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == 'open "Nonexistent"'
            await ack(ws, c, ok=False, error="open_not_found")
            assert "no app or folder" in (await until(ws, "error", code="instant"))["message"]

    asyncio.run(run())


def test_spoken_click_lands_at_the_pointer_from_push_to_talk(monkeypatch):
    """Voice: synthesized PCM and a fake recognizer, never the microphone."""
    NoNetwork(monkeypatch)

    async def run():
        async with client("dry-run", stt="fake:click") as (ws, s):
            await ws.send(HEADER.pack(2, 0, 1) + b"\x00\x10\x00\xf0" * 1200)  # a square wave, not silence
            await send(ws, "input.audio.end", pointer=dict(x=132, y=74))
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "click 64 48" and c["mode"] == "dry-run"
            await ack(ws, c)
            await until(ws, "task.updated", title="click", state="done")

    asyncio.run(run())


def test_unmatched_text_still_goes_to_the_model(monkeypatch):
    built = []

    class Planner:
        name = "fake:test"
        timing = None

        async def stream(self, *a, **kw):
            yield 'done "ok"\n'

    def provider(*args, **kwargs):
        built.append(args[0])
        return Planner()

    monkeypatch.setattr("freefall.server.session.get_provider", provider)
    monkeypatch.setenv(
        "OPENAI_API_KEY", "test-key"
    )  # stand-in planner: no real key, but a task's start checks that one is set (missing_key)

    async def run():
        async with client("dry-run", decider="fake") as (ws, s):
            await send(ws, "input.text.append", text="find the cheapest flight")
            await until(ws, "computer.label.updated", label="Thinking")
            await ack(ws, (await until(ws, "computer.commands"))["cmds"][0])  # the model's done line
            await asyncio.wait_for(s.job, 3)
            # "again" with no scroll in the last 15 s is not instant either.
            await send(ws, "input.text.append", text="again")
            await until(ws, "computer.label.updated", label="Thinking")
            await ack(ws, (await until(ws, "computer.commands"))["cmds"][0])
            await asyncio.wait_for(s.job, 3)

    asyncio.run(run())
    assert built == ["openai:gpt-6-luna", "openai:gpt-6-luna"]


def test_mandarin_shortcuts_respect_platform_and_browser_scope():
    assert instant.match("放大", platform="windows").keys == ("control", "=")
    assert instant.match("刷新页面。", platform="windows", app="msedge.exe").keys == ("control", "r")
    assert instant.match("刷新页面", platform="windows", app="notepad") is None
    assert instant.match("向下滚动然后点击确认", platform="windows") is None


def test_a_repeat_stays_in_the_app_the_scroll_was_made_in():
    """The user means the window they were looking at: once another app has
    input, "again" is not that scroll any more and goes to the planner."""
    made = (100.0, 0, 120, "Safari")
    same = instant.match("again", last_scroll=made, now=105.0, app="Safari")
    assert same is not None and same.kind == "repeat" and same.dy == 120
    assert instant.match("a little more", last_scroll=made, now=105.0, app="safari.app") is not None
    assert instant.match("again", last_scroll=made, now=105.0, app="Notes") is None
    # "another page" without a scroll to repeat falls back to a page in the app
    # that has input now, never to the other app's scroll.
    other = instant.match("another page", last_scroll=(100.0, 0, 680, "Safari"), now=105.0, app="Notes")
    assert other is not None and other.kind == "scroll" and other.pages == 1.0


def test_a_repeat_with_no_app_reported_keeps_the_plain_window():
    # A client that never reports the frontmost app: nothing to compare, so the
    # 15 s window alone decides, as before.
    assert instant.match("again", last_scroll=(100.0, 0, 120, None), now=105.0, app=None).kind == "repeat"
    assert instant.match("again", last_scroll=(100.0, 0, 120), now=105.0, app="Notes").kind == "repeat"
    assert instant.match("again", last_scroll=(100.0, 0, 120, "Safari"), now=130.0, app="Safari") is None


def test_mandarin_open_strips_modal_particles_and_routes_new_window_to_planner():
    assert instant.match("打开WPS啊！", platform="windows") == instant.Intent("open", text="WPS")
    assert instant.match("打开WPS啊。", platform="windows") == instant.Intent("open", text="WPS")
    assert instant.match("打开WPS一下啊！", platform="windows") == instant.Intent("open", text="WPS")
    assert instant.match("打开一下记事本。", platform="windows") == instant.Intent("open", text="记事本")
    assert instant.match("打开记事本吧。", platform="windows") == instant.Intent("open", text="记事本")
    assert instant.match("打开一个浏览器。", platform="windows") == instant.Intent("open", text="浏览器")
    assert instant.match("打开个浏览器。", platform="windows") == instant.Intent("open", text="浏览器")
    # Preserve real app/site/settings names ending in 吧 or starting with 新 / 个.
    assert instant.match("打开百度贴吧", platform="windows") == instant.Intent("open", text="百度贴吧")
    assert instant.match("打开新浪", platform="windows") == instant.Intent("open", text="新浪")
    assert instant.match("打开个性化设置", platform="windows") == instant.Intent(
        "open", text="Personalization settings"
    )
    # Degenerate or fresh-document/window requests never fire invalid instant open commands.
    for phrase in (
        "打开吧",
        "打开一个",
        "打开软件",
        "打开一个新的记事本。",
        "打开一个新记事本",
        "打开个新窗口",
        "打开新的记事本",
        "打开新记事本",
        "打开新建标签页",
        "打开新窗口",
        "打开新标签页",
        "打开另一个浏览器",
        "打开Word文档。",
        "打开一个Word文档",
        "打开一个文档。",
        "打开个文档",
        "打开一个图片",
        "打开一个视频",
        "打开一个音乐",
        "打开一个下载",
        "打开文件夹",
        "打开一个文件夹",
        "打开项目文件夹",
        "打开工作目录",
        "打开产品图片",
        "打开WPS文档",
        "打开Excel表格",
        "打开PPT文件",
        "open word document",
        "open word doc",
        "open excel file",
        "open excel sheet",
        "open pdf",
        "open folder",
        "open the folder",
        "open directory",
    ):
        assert instant.match(phrase, platform="windows") is None, phrase
    # Known folder aliases ("文档" / "我的文档" / "图片" / "下载文件夹") and real app names still open instantaneously.
    assert instant.match("打开文档", platform="windows") == instant.Intent("open", text="Documents")
    assert instant.match("打开我的文档", platform="windows") == instant.Intent("open", text="Documents")
    assert instant.match("打开图片", platform="windows") == instant.Intent("open", text="Pictures")
    assert instant.match("打开视频", platform="windows") == instant.Intent("open", text="Videos")
    assert instant.match("打开下载文件夹", platform="windows") == instant.Intent("open", text="Downloads")
    assert instant.match("打开主目录", platform="windows") == instant.Intent("open", text="Home")
    assert instant.match("open Documents", platform="windows") == instant.Intent("open", text="Documents")
    assert instant.match("open the Downloads folder", platform="windows") == instant.Intent("open", text="Downloads")
    assert instant.match("打开Word", platform="windows") == instant.Intent("open", text="Word")
    assert instant.match("打开WPS", platform="windows") == instant.Intent("open", text="WPS")


def test_windows_notepad_new_tab_and_close_tab_shortcuts():
    assert instant.match("新建标签页。", platform="windows", app="Notepad").keys == ("control", "n")
    assert instant.match("新建一个标签页。", platform="windows", app="Windows Notepad").keys == ("control", "n")
    assert instant.match("开个新标签页", platform="windows", app="记事本").keys == ("control", "n")
    assert instant.match("打开新标签页", platform="windows", app="Notepad").keys == ("control", "n")
    assert instant.match("new tab", platform="windows", app=r"C:\Windows\System32\notepad.exe").keys == ("control", "n")
    assert instant.match("关闭标签页。", platform="windows", app="记事本").keys == ("control", "w")
    assert instant.match("关闭当前标签页。", platform="windows", app="Notepad").keys == ("control", "w")
    assert instant.match("close tab", platform="windows", app="notepad.exe").keys == ("control", "w")
    # Browsers keep Ctrl+T / Ctrl+W; Notepad++, non-Windows Notepad, and browser-only reload stay unaffected.
    assert instant.match("新建标签页。", platform="windows", app="Google Chrome").keys == ("control", "t")
    assert instant.match("打开新标签页", platform="windows", app="Google Chrome").keys == ("control", "t")
    assert instant.match("新建标签页。", platform="windows", app="Notepad++") is None
    assert instant.match("新建标签页。", platform="macos", app="Notepad") is None
    assert instant.match("刷新页面。", platform="windows", app="Notepad") is None


def test_mandarin_editor_shortcuts_and_single_clause_instant_typing():
    # Common document editing keys execute locally without calling the planner.
    for phrase in ("换行。", "换一行", "再换行。", "回车。", "按回车", "按一下回车"):
        assert instant.match(phrase, platform="windows") == instant.Intent("press", keys=("return",)), phrase
    assert instant.match("空格。", platform="windows") == instant.Intent("press", keys=("space",))
    for phrase in ("退格。", "按退格", "删一个字", "删除一个字"):
        intent = instant.match(phrase, platform="windows")
        assert intent == instant.Intent("press", keys=("delete",)), phrase
        planned = instant.plan(intent, 640, 400)
        assert planned == ["press backspace"]
        parsed = parse_line(planned[0], platform="windows")
        assert parsed.args["keys"] == ["delete"]
    assert instant.match("剪切。", platform="windows") == instant.Intent("press", keys=("control", "x"))
    assert instant.match("重做。", platform="windows") == instant.Intent("press", keys=("control", "y"))
    assert instant.match("重做。", platform="macos") == instant.Intent("press", keys=("cmd", "shift", "z"))

    # Single-clause Chinese dictation maps directly to instant `type`.
    assert instant.match("输入一二三。", platform="windows") == instant.Intent("type", text="一二三")
    assert instant.match("输入，一二三。", platform="windows") == instant.Intent("type", text="一二三")
    assert instant.match("输入一下一二三。", platform="windows") == instant.Intent("type", text="一二三")
    assert instant.match("输入“一下”", platform="windows") == instant.Intent("type", text="一下")
    assert instant.match("输入“我爱你”。", platform="windows") == instant.Intent("type", text="我爱你")
    assert instant.match("写入中国，我爱你。", platform="windows") == instant.Intent("type", text="中国，我爱你")
    assert instant.match("输入明天再见。", platform="windows") == instant.Intent("type", text="明天再见")
    assert instant.match("帮我输入：Hello World。", platform="windows") == instant.Intent("type", text="Hello World")

    # Multi-step, question, degenerate/status, IME/noun, or placeholder phrases stay on the visual planner.
    for phrase in (
        "输入一下。",
        "打字一下。",
        "输入：",
        "输入，",
        "输入一下：",
        "输入不了。",
        "输入不上。",
        "输入失败。",
        "输入完毕。",
        "输入好了。",
        "输入框",
        "输入法",
        "输入法切换",
        "打字机",
        "输入一二三然后换行",
        "输入一二三再点确定",
        "输入一二三并退格",
        "输入一二三全选",
        "输入百度搜索天气",
        "输入百度，执行呢？",
        "输入一个名字",
        "输入密码",
        "输入内容",
        "输入文件名",
        "输入到搜索框",
        "写入文档",
        "写入文件",
        "换行，输入一二三。",
        "在记事本里输入我爱你",
    ):
        assert instant.match(phrase, platform="windows") is None, phrase


def test_mandarin_open_localized_browsers_and_quoted_targets():
    for phrase in (
        "打开谷歌浏览器",
        "打开谷歌浏览器。",
        '打开"谷歌浏览器"',
        "打开“谷歌浏览器”",
        "打开，谷歌浏览器。",
        "帮我打开谷歌浏览器吧",
        "打开Chrome浏览器",
        "打开Google浏览器",
    ):
        assert instant.match(phrase, platform="windows") == instant.Intent("open", text="Google Chrome"), phrase

    assert instant.match("打开火狐浏览器", platform="windows") == instant.Intent("open", text="Firefox")
    assert instant.match("打开微软浏览器", platform="windows") == instant.Intent("open", text="Microsoft Edge")
    assert instant.match("打开Edge浏览器", platform="windows") == instant.Intent("open", text="Microsoft Edge")
    assert instant.match("打开谷歌", platform="windows") == instant.Intent("open", text="https://www.google.com")
    assert instant.match('打开"记事本"', platform="windows") == instant.Intent("open", text="记事本")

    # Multi-step or empty-quoted phrases still stay on the visual planner.
    for phrase in (
        "打开谷歌浏览器，然后搜索百度",
        '打开"谷歌浏览器"然后搜索天气',
        "打开“”",
        '打开""',
        "打开，然后关闭",
    ):
        assert instant.match(phrase, platform="windows") is None, phrase


def test_instant_open_not_found_falls_back_to_planner_in_live_mode(monkeypatch):
    NoNetwork(monkeypatch)
    seen_hints: list[list[str]] = []

    class Planner:
        name = "openai:gpt-4o"
        timing = None

        async def stream(self, *a, **kw):
            yield 'done "opened via icon"\n'

    def fake_provider(*args, **kwargs):
        return Planner()

    monkeypatch.setattr("freefall.server.session.get_provider", fake_provider)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-offline-only")

    async def run():
        async with client("drive", provider="openai:gpt-4o", decider="local") as (ws, s):
            orig_brain = s.brain

            def spy_brain(*args, **kwargs):
                b = orig_brain(*args, **kwargs)
                if kwargs.get("planning"):
                    seen_hints.append(b.hints)
                return b

            monkeypatch.setattr(s, "brain", spy_brain)
            # App name unknown to instant open returns open_not_found -> hands off to planner.
            await send(ws, "input.text.append", text="打开某小众工具")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == 'open "某小众工具"'
            await ack(ws, c, ok=False, error="open_not_found: app not found")
            await until(ws, "computer.label.updated", label="Thinking")
            done_cmd = (await until(ws, "computer.commands"))["cmds"][0]
            assert done_cmd["line"] == 'done "opened via icon"'
            await ack(ws, done_cmd)
            done = await until(ws, "task.updated", state="done")
            assert done["title"] == "打开某小众工具"
            await asyncio.wait_for(s.job, 1)
            assert seen_hints and any("open_not_found" in h for h in seen_hints[0])

            # URL open_not_found never falls back to the planner.
            seen_hints.clear()
            await send(ws, "input.text.append", text="open https://example.com")
            c2 = (await until(ws, "computer.commands"))["cmds"][0]
            await ack(ws, c2, ok=False, error="open_not_found")
            assert "no app or folder" in (await until(ws, "error", code="instant"))["message"]
            await asyncio.wait_for(s.job, 1)
            assert not seen_hints

        # Dry-run mode never falls back to the planner even when a provider key is set.
        seen_hints.clear()
        async with client("dry-run", provider="openai:gpt-4o", decider="local") as (ws, s):
            await send(ws, "input.text.append", text="打开某小众工具")
            c3 = (await until(ws, "computer.commands"))["cmds"][0]
            await ack(ws, c3, ok=False, error="open_not_found")
            assert "no app or folder" in (await until(ws, "error", code="instant"))["message"]
            await asyncio.wait_for(s.job, 1)
            assert not seen_hints

    asyncio.run(run())
