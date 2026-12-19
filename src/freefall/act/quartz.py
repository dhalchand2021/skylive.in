"""Live input injection with Quartz CGEvent. Only used with --live.

Every event we post carries OUR_TAG in kCGEventSourceUserData so the
listen-only tap in `interrupt.py` can tell agent input from user input.
"""

from __future__ import annotations

import ctypes
import math
import sys
import time

from .events import OSEvent

OUR_TAG = 0x05C7D1FE  # "freefall" marker in kCGEventSourceUserData
# kCGEventUnacceleratedPointerMovementX/Y, read by Chromium when a page
# requests Pointer Lock with `unadjustedMovement: true`.
UNACCELERATED_DELTA_X = 170
UNACCELERATED_DELTA_Y = 171
# Cap each relative step so pointer-locked clients (e.g. cloud game SDKs that
# clamp single-event deltas to ±127) do not clip large sweeps.
MAX_RELATIVE_STEP = 40
RELATIVE_STEP_SLEEP_S = 0.012


def _split_relative_steps(dx: int, dy: int, max_step: int = MAX_RELATIVE_STEP) -> list[tuple[int, int]]:
    if dx == 0 and dy == 0:
        return []
    span = max(abs(dx), abs(dy))
    count = max(1, math.ceil(span / max(1, max_step)))
    steps: list[tuple[int, int]] = []
    sent_x = 0
    sent_y = 0
    for i in range(1, count + 1):
        nx = round(dx * i / count)
        ny = round(dy * i / count)
        sx = int(nx - sent_x)
        sy = int(ny - sent_y)
        sent_x, sent_y = nx, ny
        if sx != 0 or sy != 0:
            steps.append((sx, sy))
    return steps


class QuartzBackend:
    name = "quartz"

    def __init__(self) -> None:
        import Quartz as Q

        self.Q = Q
        self.source = Q.CGEventSourceCreate(Q.kCGEventSourceStateHIDSystemState)
        # Let our events through even right after real user input.
        Q.CGEventSourceSetLocalEventsSuppressionInterval(self.source, 0.0)
        self.buttons_down: set[str] = set()
        self.down_codes: dict[str, int] = {}
        self.down_flags: dict[str, int] = {}  # layer modifiers each held key was pressed with
        self._layout_fp: tuple[str, ...] | None = None
        self._char_table: dict[str, tuple[int, int]] = {}
        self._last_pos: tuple[float, float] | None = None
        self._delta_origin: tuple[float, float] | None = None
        self._delta_sent: tuple[int, int] = (0, 0)
        self._locked_anchor: tuple[float, float] | None = None
        self._cg = None

    def _reset_delta_track(self, x: float, y: float) -> None:
        self._delta_origin = (x, y)
        self._delta_sent = (0, 0)

    def _consume_delta(self, x: float, y: float, fallback_origin: tuple[float, float]) -> tuple[int, int]:
        origin = getattr(self, "_delta_origin", None)
        sent_x, sent_y = getattr(self, "_delta_sent", (0, 0))
        if origin is None:
            origin = fallback_origin
            sent_x, sent_y = 0, 0
        target_x = round(x - origin[0])
        target_y = round(y - origin[1])
        dx = target_x - sent_x
        dy = target_y - sent_y
        self._delta_origin = origin
        self._delta_sent = (target_x, target_y)
        return int(dx), int(dy)

    def _cursor_visible(self) -> bool:
        if sys.platform != "darwin":
            return True
        try:
            cg = getattr(self, "_cg", None)
            if cg is None:
                cg = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
                cg.CGCursorIsVisible.restype = ctypes.c_bool
                self._cg = cg
            return bool(cg.CGCursorIsVisible())
        except Exception:
            return True

    def _sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    def _set_mouse_deltas(self, ev, dx: int, dy: int) -> None:
        Q = self.Q
        for field, val in (
            (Q.kCGMouseEventDeltaX, dx),
            (Q.kCGMouseEventDeltaY, dy),
            (UNACCELERATED_DELTA_X, dx),
            (UNACCELERATED_DELTA_Y, dy),
        ):
            Q.CGEventSetIntegerValueField(ev, field, int(val))

    def _tag(self, ev) -> None:
        self.Q.CGEventSetIntegerValueField(ev, self.Q.kCGEventSourceUserData, OUR_TAG)

    def _post(self, ev, flags: int) -> None:
        Q = self.Q
        Q.CGEventSetFlags(ev, flags)
        self._tag(ev)
        Q.CGEventPost(Q.kCGHIDEventTap, ev)

    def _cursor(self) -> tuple[float, float]:
        p = self.Q.CGEventGetLocation(self.Q.CGEventCreate(None))
        return p.x, p.y

    def _mouse_types(self, button: str):
        Q = self.Q
        return {
            "left": (Q.kCGEventLeftMouseDown, Q.kCGEventLeftMouseUp, Q.kCGEventLeftMouseDragged, Q.kCGMouseButtonLeft),
            "right": (
                Q.kCGEventRightMouseDown,
                Q.kCGEventRightMouseUp,
                Q.kCGEventRightMouseDragged,
                Q.kCGMouseButtonRight,
            ),
            "middle": (
                Q.kCGEventOtherMouseDown,
                Q.kCGEventOtherMouseUp,
                Q.kCGEventOtherMouseDragged,
                Q.kCGMouseButtonCenter,
            ),
        }[button]

    def _probe_char(self, code: int, flags: int) -> str:
        """The character `code` types with `flags` on the active layout (never posted)."""
        from AppKit import NSEvent, NSEventTypeKeyDown

        probe = self.Q.CGEventCreateKeyboardEvent(self.source, code, True)
        self.Q.CGEventSetFlags(probe, flags)
        event = NSEvent.eventWithCGEvent_(probe)
        if not event or event.type() != NSEventTypeKeyDown:
            return ""
        return (event.characters() or "").lower()

    def _layout_table(self) -> dict[str, tuple[int, int]]:
        Q = self.Q
        layers = (
            0,
            Q.kCGEventFlagMaskShift,
            Q.kCGEventFlagMaskAlternate,
            Q.kCGEventFlagMaskShift | Q.kCGEventFlagMaskAlternate,
        )
        # Main keyboard keys only, across the plain, Shift and Option layers, so
        # ISO and non-US punctuation (which often needs Shift or Option)
        # resolves without falling back to numeric keypad codes.
        main_codes = (*range(51), 93, 94)
        table: dict[str, tuple[int, int]] = {}
        for flags in layers:
            for code in main_codes:
                ch = self._probe_char(code, flags)
                if len(ch) == 1 and ord(ch) >= 0x20 and ch not in table:
                    table[ch] = (code, flags)
        return table

    def character_stroke(self, key: str) -> tuple[int, int]:
        """(key code, layer flags) that type `key` on the active layout.

        Resolved without posting anything. Never substitutes ANSI positions
        when the layout cannot produce the character. The table is rebuilt
        when a fingerprint of the layout changes."""
        fp_codes = (0, 6, 10, 12, 24, 29, 30, 33, 43, 50)
        fp = tuple(self._probe_char(code, 0) for code in fp_codes)
        if fp != self._layout_fp or not self._char_table:
            self._char_table = self._layout_table()
            self._layout_fp = fp
        stroke = self._char_table.get(key)
        if stroke is None:
            raise ValueError("unavailable key in active layout")
        return stroke

    def post(self, e: OSEvent) -> None:
        Q = self.Q
        if e.kind == "sleep":
            self._sleep(e.ms / 1000.0)
            return
        if e.kind != "mouse_move":
            self._locked_anchor = None
        if e.kind in {"mouse_move", "mouse_down", "mouse_up", "mouse_drag"}:
            last_pos = getattr(self, "_last_pos", None)
            x, y = (e.x, e.y) if e.x is not None else (last_pos if last_pos is not None else self._cursor())
            down_t, up_t, drag_t, btn = self._mouse_types(e.button)
            is_drag = e.kind == "mouse_drag" or (e.kind == "mouse_move" and bool(self.buttons_down))
            if e.kind == "mouse_move" and not is_drag:
                if not self._cursor_visible():
                    anchor = getattr(self, "_locked_anchor", None)
                    self._locked_anchor = (x, y)
                    self._last_pos = (x, y)
                    if anchor is None:
                        self._reset_delta_track(x, y)
                        return
                    total_dx, total_dy = self._consume_delta(x, y, anchor)
                    steps = _split_relative_steps(total_dx, total_dy)
                    for idx, (sdx, sdy) in enumerate(steps):
                        ev = Q.CGEventCreateMouseEvent(self.source, Q.kCGEventMouseMoved, self._cursor(), btn)
                        self._set_mouse_deltas(ev, sdx, sdy)
                        self._post(ev, e.flags)
                        if idx + 1 < len(steps):
                            self._sleep(RELATIVE_STEP_SLEEP_S)
                    return
                self._locked_anchor = None
                if getattr(self, "_delta_origin", None) is None:
                    self._reset_delta_track(x, y)
                    dx, dy = 0, 0
                else:
                    dx, dy = self._consume_delta(x, y, (x, y))
                ev = Q.CGEventCreateMouseEvent(self.source, Q.kCGEventMouseMoved, (x, y), btn)
                self._set_mouse_deltas(ev, dx, dy)
                self._post(ev, e.flags)
                self._last_pos = (x, y)
                return
            if is_drag:
                prev = last_pos if last_pos is not None else self._cursor()
                total_dx, total_dy = self._consume_delta(x, y, prev)
                locked = not self._cursor_visible()
                steps = _split_relative_steps(total_dx, total_dy)
                if not steps:
                    pos = self._cursor() if locked else (x, y)
                    ev = Q.CGEventCreateMouseEvent(self.source, drag_t, pos, btn)
                    self._set_mouse_deltas(ev, 0, 0)
                    self._post(ev, e.flags)
                else:
                    for idx, (sdx, sdy) in enumerate(steps):
                        frac = (idx + 1) / len(steps)
                        pos = (
                            self._cursor()
                            if locked
                            else (
                                (x, y)
                                if idx + 1 == len(steps)
                                else (prev[0] + (x - prev[0]) * frac, prev[1] + (y - prev[1]) * frac)
                            )
                        )
                        ev = Q.CGEventCreateMouseEvent(self.source, drag_t, pos, btn)
                        self._set_mouse_deltas(ev, sdx, sdy)
                        self._post(ev, e.flags)
                        if idx + 1 < len(steps):
                            self._sleep(RELATIVE_STEP_SLEEP_S)
                self._last_pos = (x, y)
                return
            if e.kind == "mouse_down":
                etype = down_t
                self.buttons_down.add(e.button)
            else:
                etype = up_t
                self.buttons_down.discard(e.button)
            ev = Q.CGEventCreateMouseEvent(self.source, etype, (x, y), btn)
            Q.CGEventSetIntegerValueField(ev, Q.kCGMouseEventClickState, e.click_state)
            self._post(ev, e.flags)
            self._last_pos = (x, y)
            self._reset_delta_track(x, y)
            return
        if e.kind in {"key_down", "key_up"}:
            down = e.kind == "key_down"
            # A key goes up with the code and layer flags it went down with,
            # even if the layout changed while it was held.
            code = self.down_codes.get(e.key)
            extra = self.down_flags.get(e.key, 0)
            if code is None:
                code, extra = self.character_stroke(e.key) if len(e.key) == 1 else (e.keycode, 0)
            ev = Q.CGEventCreateKeyboardEvent(self.source, code, down)
            self._post(ev, e.flags | extra)
            if down:
                self.down_codes[e.key] = code
                self.down_flags[e.key] = extra
            else:
                self.down_codes.pop(e.key, None)
                self.down_flags.pop(e.key, None)
            return
        if e.kind == "unicode":
            for down in (True, False):
                ev = Q.CGEventCreateKeyboardEvent(self.source, 0, down)
                Q.CGEventKeyboardSetUnicodeString(ev, len(e.text.encode("utf-16-le")) // 2, e.text)
                self._post(ev, e.flags)
            time.sleep(0.004)
            return
        if e.kind == "scroll":
            ev = Q.CGEventCreateScrollWheelEvent(self.source, Q.kCGScrollEventUnitLine, 2, e.dy, e.dx)
            self._post(ev, e.flags)
            return
        raise ValueError(f"unknown event kind {e.kind}")


class DryRunBackend:
    """Records events instead of posting them. Injects nothing."""

    name = "dry-run"

    def __init__(self) -> None:
        self.posted: list[OSEvent] = []

    def post(self, e: OSEvent) -> None:
        self.posted.append(e)
