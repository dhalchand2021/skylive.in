import asyncio

import pytest

from freefall.act.events import HeldState, plan_events, release_all
from freefall.act.executor import Executor
from freefall.act.interrupt import ESC_KEYCODE, UserInputMonitor
from freefall.act.keys import KEY_CODES, MODIFIER_FLAGS, parse_combo
from freefall.act.mapping import Mapping
from freefall.act.quartz import DryRunBackend
from freefall.clock import SessionClock
from freefall.commands import parse_line
from freefall.safety.killswitch import KillSwitch
from freefall.types import DisplayGeometry, Frame
from brain_host import as_brain_host


@pytest.fixture(autouse=True)
def _mac_brain(monkeypatch):
    # The gates in this file name macOS: the brain reads key names like a Mac
    # on every runner (tests/conftest.py).
    as_brain_host(monkeypatch, "macos")


RETINA = Mapping(shot_w=1280, shot_h=831, origin_x=0, origin_y=0, width_pt=1512, height_pt=982)


def test_failed_chord_releases_only_posted_keys():
    class Failing(DryRunBackend):
        def post(self, event):
            if event.key == "a":
                raise RuntimeError("unavailable")
            super().post(event)

    backend = Failing()
    executor = Executor(backend, SessionClock())
    with pytest.raises(RuntimeError):
        asyncio.run(executor.execute(parse_line("press cmd+a"), None))
    assert [(e.kind, e.key) for e in backend.posted] == [("key_down", "cmd"), ("key_up", "cmd")]
    assert not executor.held.keys


def test_layout_key_up_uses_original_code():
    from types import SimpleNamespace
    from freefall.act.quartz import QuartzBackend

    backend = QuartzBackend.__new__(QuartzBackend)
    backend.source = None
    backend.down_codes = {}
    backend.down_flags = {}
    backend.Q = SimpleNamespace(CGEventCreateKeyboardEvent=lambda source, code, down: (code, down))
    sent = []
    backend._post = lambda event, flags: sent.append((event, flags))
    backend.character_stroke = lambda key: (12, 0x20000)
    down, up = plan("press a")
    backend.post(down)
    backend.character_stroke = lambda key: (0, 0)
    backend.post(up)
    assert sent == [((12, True), 0x20000), ((12, False), 0x20000)]


def test_parse_combo_plus_and_safety():
    from freefall.safety.gate import SafetyGate

    assert parse_combo("+") is None
    assert parse_combo("plus") == ["+"]
    assert parse_combo("cmd++") == ["cmd", "+"]
    assert parse_combo("cmd+plus") == ["cmd", "+"]
    gate = SafetyGate(decider=None, platform="macos")
    assert asyncio.run(gate.check(parse_line("press cmd++"))).action == "allow"
    assert asyncio.run(gate.check(parse_line("press cmd+plus"))).action == "allow"


def test_layout_shifted_and_option_punctuation():
    """Italian ISO layout stub: no real keyboard, nothing is posted."""
    from types import SimpleNamespace

    from freefall.act.quartz import QuartzBackend

    shift = MODIFIER_FLAGS["shift"]
    option = MODIFIER_FLAGS["option"]
    iso_map = {
        (0, 0): "a",
        (6, 0): "z",
        (10, 0): "\\",
        (12, 0): "q",
        (24, 0): "ì",
        (29, 0): "0",
        (30, 0): "+",
        (33, 0): "è",
        (43, 0): ",",
        (50, 0): "<",
        (29, shift): "=",
        (43, shift): ";",
        (10, option): "`",
        (30, option): "]",
        (33, option): "[",
    }

    backend = QuartzBackend.__new__(QuartzBackend)
    backend.source = None
    backend.down_codes = {}
    backend.down_flags = {}
    backend._layout_fp = None
    backend._char_table = {}
    backend.Q = SimpleNamespace(
        kCGEventFlagMaskShift=shift,
        kCGEventFlagMaskAlternate=option,
        CGEventCreateKeyboardEvent=lambda source, code, down: (code, down),
    )
    sent = []
    backend._post = lambda event, flags: sent.append((event, flags))
    backend._probe_char = lambda code, flags: iso_map.get((code, flags), "")

    assert backend.character_stroke("+") == (30, 0)
    assert backend.character_stroke("=") == (29, shift)
    assert backend.character_stroke("[") == (33, option)
    assert backend.character_stroke("`") == (10, option)
    with pytest.raises(ValueError, match="unavailable key"):
        backend.character_stroke("~")

    for ev in plan("press cmd+="):
        backend.post(ev)
    assert sent == [
        ((KEY_CODES["cmd"], True), MODIFIER_FLAGS["cmd"]),
        ((29, True), MODIFIER_FLAGS["cmd"] | shift),
        ((29, False), MODIFIER_FLAGS["cmd"] | shift),
        ((KEY_CODES["cmd"], False), 0),
    ]

    # The table is rebuilt when the active layout changes.
    iso_map[(30, 0)] = "]"
    assert backend.character_stroke("]") == (30, 0)


def test_retina_mapping_to_points():
    x, y = RETINA.to_global(640, 415)
    assert abs(x - 756.6) < 1 and abs(y - 491) < 1
    assert RETINA.to_global(0, 0) == (0.6, 0.6)
    # clamps outside points into the screenshot
    gx, gy = RETINA.to_global(5000, -5)
    assert gx < 1512 and gy < 1


def test_secondary_display_with_negative_origin():
    m = Mapping(1280, 720, origin_x=-1920, origin_y=-200, width_pt=1920, height_pt=1080)
    gx, gy = m.to_global(0, 0)
    assert gx < -1918 and gy < -198
    assert m.to_shot(gx, gy) == (0, 0)
    assert m.to_shot(10, 10) is None  # main display point, not on this one


def test_mapping_from_frame():
    d = DisplayGeometry(7, 100, 50, 1000, 500, 2.0)
    f = Frame(b"", 500, 250, 0.0, display=d)
    m = Mapping.for_frame(f)
    assert m.to_global(250, 125) == (601.0, 301.0)


def plan(line, held=None):
    return plan_events(parse_line(line), RETINA, held or HeldState())


def test_click_double_and_buttons():
    evs = plan("click 100 100 right x2")
    kinds = [e.kind for e in evs]
    assert kinds == ["mouse_move", "mouse_down", "mouse_up", "mouse_down", "mouse_up"]
    assert evs[3].click_state == 2 and evs[1].button == "right"
    assert [e.click_state for e in plan("double 1 1") if e.kind == "mouse_down"] == [1, 2]


def test_press_combo_flags_and_order():
    evs = plan("press cmd+shift+t")
    assert [(e.kind, e.key) for e in evs] == [
        ("key_down", "cmd"),
        ("key_down", "shift"),
        ("key_down", "t"),
        ("key_up", "t"),
        ("key_up", "shift"),
        ("key_up", "cmd"),
    ]
    t_down = evs[2]
    assert t_down.flags == MODIFIER_FLAGS["cmd"] | MODIFIER_FLAGS["shift"]
    assert t_down.keycode == KEY_CODES["t"]
    assert evs[-1].flags == 0


def test_hold_applies_flags_to_clicks_and_release_all():
    held = HeldState()
    assert plan("hold cmd", held)[0].kind == "key_down"
    assert plan("hold cmd", held) == []  # idempotent
    click = plan("click 10 10", held)
    assert all(e.flags == MODIFIER_FLAGS["cmd"] for e in click)
    assert held.describe() == "cmd"
    evs = release_all(held)
    assert [(e.kind, e.key) for e in evs] == [("key_up", "cmd")]
    assert held.describe() == "none"


def test_type_chunks_and_scroll_direction():
    evs = plan('type "' + "x" * 45 + '"')
    assert [len(e.text) for e in evs] == [20, 20, 5]
    sc = plan("scroll 10 10 0 400")[1]
    assert sc.kind == "scroll" and sc.dy < 0  # positive DY = scroll down = negative wheel
    assert plan("scroll 10 10 0 -5")[1].dy == 1


def test_drag_has_down_moves_up():
    kinds = [e.kind for e in plan("drag 0 0 100 100") if e.kind != "sleep"]
    assert kinds[0] == "mouse_move" and kinds[1] == "mouse_down" and kinds[-1] == "mouse_up"
    assert kinds.count("mouse_drag") == 8


def test_parse_combo_aliases():
    assert parse_combo("ctrl+alt+del") == ["control", "option", "forwarddelete"]
    assert parse_combo("cmd+nope") is None


@pytest.mark.parametrize(("size", "stop_at"), [(7, 1), (45, 1), (45, 3)])
def test_live_typing_honours_a_stop_even_during_the_last_chunk(size, stop_at):
    ks = KillSwitch()

    class StopDuringTyping(DryRunBackend):
        chunks = 0

        def post(self, event):
            super().post(event)
            if event.kind == "unicode":
                self.chunks += 1
                if self.chunks == stop_at:
                    asyncio.get_running_loop().call_soon(ks.trigger, "stop")

    backend = StopDuringTyping()
    executor = Executor(backend, SessionClock(), ks, live=True)

    async def go():
        await executor.execute(parse_line("hold shift"), None)
        return await executor.execute(parse_line('type "' + "x" * size + '"'), None)

    result = asyncio.run(go())
    assert result.error == "stopped by kill switch" and not result.injected
    assert [e.kind for e in backend.posted] == ["key_down"] + ["unicode"] * stop_at + ["key_up"]
    assert result.events == backend.posted[1:-1]
    assert "".join(e.text for e in result.events) == "x" * min(size, 20 * stop_at)
    assert backend.posted[-1].key == "shift" and not executor.held.keys


def test_live_typing_ignores_earlier_input_and_its_own_tagged_events():
    monitor = UserInputMonitor(KillSwitch())
    monitor.handle("mouse_down", None, tagged=False)

    class Tagged(DryRunBackend):
        def post(self, event):
            super().post(event)
            monitor.handle("key_down", 0, tagged=True)

    backend = Tagged()
    executor = Executor(backend, SessionClock(), live=True)
    executor.user_event_count = lambda: monitor.user_events
    text = "a" * 20 + "b" * 20 + "last"
    result = asyncio.run(executor.execute(parse_line(f'type "{text}"'), None))
    assert result.error is None and result.injected
    assert [e.text for e in backend.posted] == ["a" * 20, "b" * 20, "last"]


def test_live_typing_stops_on_esc_twice_during_the_last_chunk():
    # Esc x2 reaches the kill switch through the input monitor, as on a real
    # keyboard. Fake input only: nothing is posted to the OS.
    ks = KillSwitch()
    monitor = UserInputMonitor(ks)

    class EscTwice(DryRunBackend):
        def post(self, event):
            super().post(event)
            if event.kind == "unicode":
                monitor.handle("key_down", ESC_KEYCODE, tagged=False, now=10.0)
                monitor.handle("key_down", ESC_KEYCODE, tagged=False, now=10.2)

    backend = EscTwice()
    executor = Executor(backend, SessionClock(), ks, live=True)
    executor.user_event_count = lambda: monitor.user_events

    async def go():
        await executor.execute(parse_line("hold shift"), None)
        return await executor.execute(parse_line('type "seven!!"'), None)

    result = asyncio.run(go())
    assert ks.reason == "Esc pressed twice"
    assert result.error == "stopped by kill switch" and not result.injected
    assert [e.kind for e in backend.posted] == ["key_down", "unicode", "key_up"]
    assert backend.posted[-1].key == "shift" and not executor.held.keys


def test_executor_dry_run_records_and_honours_killswitch():
    async def go():
        ks = KillSwitch()
        backend = DryRunBackend()
        ex = Executor(backend, SessionClock(), ks, live=False)
        frame = Frame(b"", 1280, 831, 0.0, display=DisplayGeometry(1, 0, 0, 1512, 982))
        r = await ex.execute(parse_line("click 10 10"), frame)
        assert r.error is None and not r.injected and len(backend.posted) == 3
        r = await ex.execute(parse_line('say "hi"'), frame)
        assert r.events == []
        ks.trigger("test")
        r = await ex.execute(parse_line("click 10 10"), frame)
        assert r.error == "stopped by kill switch"

    asyncio.run(go())


def test_input_monitor_logic():
    ks = KillSwitch()
    seen = []
    killed = []
    mon = UserInputMonitor(
        ks, on_user_input=lambda kind, keycode, at: seen.append(kind), on_kill=lambda: killed.append(1)
    )
    mon.handle("mouse_move", None, tagged=True, now=0.0)  # our own event: ignored
    assert seen == []
    mon.handle("mouse_down", None, tagged=False, now=0.1)
    assert seen == ["mouse_down"]
    mon.handle("key_down", ESC_KEYCODE, tagged=False, now=1.0)
    assert not ks.stopped
    mon.handle("key_down", ESC_KEYCODE, tagged=False, now=2.5)  # too slow
    assert not ks.stopped
    mon.handle("key_down", ESC_KEYCODE, tagged=False, now=3.2)
    assert ks.stopped and killed == [1]


def _make_stub_quartz(visible: bool, cursor=(640.0, 400.0)):
    from types import SimpleNamespace

    from freefall.act.quartz import QuartzBackend

    backend = QuartzBackend.__new__(QuartzBackend)
    backend.source = None
    backend.buttons_down = set()
    backend.down_codes = {}
    backend.down_flags = {}
    backend._last_pos = None
    backend._locked_anchor = None
    backend._cg = None

    def make_mouse(_src, etype, pos, btn):
        return {"type": etype, "pos": pos, "btn": btn, "fields": {}}

    def set_field(ev, field, val):
        ev["fields"][field] = val

    backend.Q = SimpleNamespace(
        kCGEventMouseMoved="moved",
        kCGEventLeftMouseDown="ldown",
        kCGEventLeftMouseUp="lup",
        kCGEventLeftMouseDragged="ldrag",
        kCGMouseButtonLeft="left",
        kCGEventRightMouseDown="rdown",
        kCGEventRightMouseUp="rup",
        kCGEventRightMouseDragged="rdrag",
        kCGMouseButtonRight="right",
        kCGEventOtherMouseDown="mdown",
        kCGEventOtherMouseUp="mup",
        kCGEventOtherMouseDragged="mdrag",
        kCGMouseButtonCenter="center",
        kCGMouseEventClickState=1,
        kCGMouseEventDeltaX=4,
        kCGMouseEventDeltaY=5,
        CGEventCreateMouseEvent=make_mouse,
        CGEventSetIntegerValueField=set_field,
    )
    sent = []
    sleeps = []
    backend._post = lambda ev, flags: sent.append((ev, flags))
    backend._cursor = lambda: cursor
    backend._cursor_visible = lambda: visible
    backend._sleep = lambda s: sleeps.append(s)
    return backend, sent, sleeps


def test_quartz_hidden_cursor_move_sets_anchor_then_posts_chunked_deltas():
    from freefall.act.events import OSEvent
    from freefall.act.quartz import MAX_RELATIVE_STEP, UNACCELERATED_DELTA_X, UNACCELERATED_DELTA_Y

    backend, sent, sleeps = _make_stub_quartz(visible=False, cursor=(640.0, 400.0))

    # First move under Pointer Lock anchors without posting a jump.
    backend.post(OSEvent("mouse_move", x=900.0, y=420.0))
    assert sent == []
    assert backend._locked_anchor == (900.0, 420.0)

    # Sleep preserves the anchor; next move (-110, +25) splits into 3 steps at locked cursor.
    backend.post(OSEvent("sleep", ms=15))
    backend.post(OSEvent("mouse_move", x=790.0, y=445.0))
    assert len(sent) == 3
    assert len(sleeps) == 3  # 15ms + 2 inter-step sleeps

    sum_dx = 0
    sum_dy = 0
    for ev, _flags in sent:
        assert ev["type"] == "moved"
        assert ev["pos"] == (640.0, 400.0)
        dx = ev["fields"][4]
        dy = ev["fields"][5]
        assert ev["fields"][UNACCELERATED_DELTA_X] == dx
        assert ev["fields"][UNACCELERATED_DELTA_Y] == dy
        assert abs(dx) <= MAX_RELATIVE_STEP and abs(dy) <= MAX_RELATIVE_STEP
        sum_dx += dx
        sum_dy += dy
    assert (sum_dx, sum_dy) == (-110, 25)

    # Non-move event resets the anchor.
    backend.post(OSEvent("mouse_down", x=500.0, y=300.0))
    assert backend._locked_anchor is None


def test_quartz_drag_writes_both_delta_pairs_visible_and_hidden():
    from freefall.act.events import OSEvent
    from freefall.act.quartz import UNACCELERATED_DELTA_X, UNACCELERATED_DELTA_Y

    # Visible cursor (e.g. desktop or transparent-cursor 3D app): moves coordinates + sets deltas.
    backend, sent, _ = _make_stub_quartz(visible=True)
    backend.post(OSEvent("mouse_down", x=800.0, y=420.0))
    backend.post(OSEvent("mouse_drag", x=700.0, y=450.0))
    drags = [ev for ev, _ in sent if ev["type"] == "ldrag"]
    assert len(drags) == 3
    assert drags[-1]["pos"] == (700.0, 450.0)
    assert sum(ev["fields"][4] for ev in drags) == -100
    assert sum(ev["fields"][5] for ev in drags) == 30
    assert all(ev["fields"][UNACCELERATED_DELTA_X] == ev["fields"][4] for ev in drags)
    assert all(ev["fields"][UNACCELERATED_DELTA_Y] == ev["fields"][5] for ev in drags)

    # Hidden cursor: stays at locked location while emitting deltas.
    backend2, sent2, _ = _make_stub_quartz(visible=False, cursor=(500.0, 350.0))
    backend2.post(OSEvent("mouse_down", x=800.0, y=420.0))
    backend2.post(OSEvent("mouse_drag", x=740.0, y=430.0))
    drags2 = [ev for ev, _ in sent2 if ev["type"] == "ldrag"]
    assert len(drags2) == 2
    assert all(ev["pos"] == (500.0, 350.0) for ev in drags2)
    assert sum(ev["fields"][4] for ev in drags2) == -60
    assert sum(ev["fields"][5] for ev in drags2) == 10


def test_quartz_visible_move_zero_drag_and_mouse_up():
    from freefall.act.events import OSEvent
    from freefall.act.quartz import UNACCELERATED_DELTA_X, UNACCELERATED_DELTA_Y

    backend, sent, _ = _make_stub_quartz(visible=True)

    # Visible moves write deltas from previous position (0 on the first move).
    backend.post(OSEvent("mouse_move", x=100.0, y=200.0))
    backend.post(OSEvent("mouse_move", x=125.0, y=190.0))
    assert sent[0][0]["fields"][4] == 0 and sent[0][0]["fields"][5] == 0
    assert sent[1][0]["pos"] == (125.0, 190.0)
    assert sent[1][0]["fields"][4] == 25 and sent[1][0]["fields"][5] == -10
    assert sent[1][0]["fields"][UNACCELERATED_DELTA_X] == 25
    assert sent[1][0]["fields"][UNACCELERATED_DELTA_Y] == -10

    # Zero-distance drag still posts a drag event with 0 deltas; mouse_up clears button state.
    backend.post(OSEvent("mouse_down", x=125.0, y=190.0, click_state=1))
    assert "left" in backend.buttons_down
    backend.post(OSEvent("mouse_drag", x=125.0, y=190.0))
    assert sent[-1][0]["type"] == "ldrag"
    assert sent[-1][0]["fields"][4] == 0 and sent[-1][0]["fields"][5] == 0
    backend.post(OSEvent("mouse_up", x=125.0, y=190.0, click_state=1))
    assert sent[-1][0]["type"] == "lup" and "left" not in backend.buttons_down


@pytest.mark.parametrize("visible", [True, False])
@pytest.mark.parametrize("dx", [3, 4, 5, 8, 11, -3, -5])
def test_quartz_planned_short_drag_preserves_exact_total_delta(visible, dx):
    from freefall.act.quartz import UNACCELERATED_DELTA_X, UNACCELERATED_DELTA_Y

    mapping = Mapping(shot_w=1000, shot_h=1000, origin_x=0, origin_y=0, width_pt=1000, height_pt=1000)
    backend, sent, _ = _make_stub_quartz(visible=visible, cursor=(500.0, 500.0))

    for ev in plan_events(parse_line(f"drag 100 100 {100 + dx} 100"), mapping, HeldState()):
        backend.post(ev)

    drags = [ev for ev, _ in sent if ev["type"] == "ldrag"]
    assert drags
    assert sum(ev["fields"][4] for ev in drags) == dx
    assert sum(ev["fields"][5] for ev in drags) == 0
    assert sum(ev["fields"][UNACCELERATED_DELTA_X] for ev in drags) == dx
    assert sum(ev["fields"][UNACCELERATED_DELTA_Y] for ev in drags) == 0

    # First visible move after release at a half-point pixel centre stays exact too.
    if visible:
        sent.clear()
        for ev in plan_events(parse_line(f"move {100 + dx + 3} 100"), mapping, HeldState()):
            backend.post(ev)
        assert len(sent) == 1
        assert sent[0][0]["fields"][4] == 3
        assert sent[0][0]["fields"][UNACCELERATED_DELTA_X] == 3


def test_quartz_hidden_cursor_fractional_moves_accumulate_without_drift():
    from freefall.act.events import OSEvent

    backend, sent, _ = _make_stub_quartz(visible=False, cursor=(500.0, 500.0))
    backend.post(OSEvent("mouse_move", x=100.5, y=100.5))
    assert sent == []
    for i in range(1, 9):
        backend.post(OSEvent("mouse_move", x=100.5 + 3.0 * i / 8.0, y=100.5))
    assert sum(ev["fields"][4] for ev, _ in sent) == 3
    assert sum(ev["fields"][5] for ev, _ in sent) == 0
