"""Listen-only OS input monitor: real user input interrupts the agent, Esc x2 kills.

macOS uses a CGEvent tap (kCGEventTapOptionListenOnly); Windows uses
WH_KEYBOARD_LL / WH_MOUSE_LL hooks. Neither modifies or blocks events. Our own
injected events carry OUR_TAG and are ignored. On macOS the tap needs Input
Monitoring permission; without it the tap cannot be created and we warn instead.
"""

from __future__ import annotations

import sys
import threading
import time
from typing import Callable

from ..safety.killswitch import KillSwitch
from .quartz import OUR_TAG

ESC_KEYCODE = 0x1B if sys.platform == "win32" else 53


class _TapRun:
    """One start()'s tap: its own stop flag and run loop.

    A tap thread can outlive the stop() that asked it to end (it is still making
    the tap, and stop() gives up after a join timeout). Its state has to be its
    own, so a later start() cannot clear the flag it checks and leave it running
    a loop nobody will stop.
    """

    __slots__ = ("stop", "loop")

    def __init__(self) -> None:
        self.stop = threading.Event()
        self.loop = None


class UserInputMonitor:
    def __init__(
        self,
        killswitch: KillSwitch,
        # (kind, keycode, at): `at` is the event's time.monotonic.
        on_user_input: Callable[[str, int | None, float], None] | None = None,
        on_kill: Callable[[], None] | None = None,
    ):
        self.killswitch = killswitch
        self.on_user_input = on_user_input
        self.on_kill = on_kill
        self.last_user_input: float | None = None  # time.monotonic
        self.user_events = 0
        self.error: str | None = None
        self._loop = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        # One start and one stop at a time, and a stop that lands before the tap
        # thread has a run loop: it then never runs one (see _run_quartz).
        self._lifecycle = threading.Lock()
        self._runs: list[_TapRun] = []  # one per tap thread that has not finished

    # Exposed for tests: feed a synthetic event description.
    def handle(self, kind: str, keycode: int | None, tagged: bool, now: float | None = None) -> None:
        if tagged:
            return
        now = time.monotonic() if now is None else now
        if kind == "key_down" and keycode == ESC_KEYCODE:
            if self.killswitch.on_escape(now) and self.on_kill:
                self.on_kill()
                return
        self.last_user_input = now
        self.user_events += 1
        if self.on_user_input:
            # The event's own time, not when its callback runs: the brain
            # judges a confirmation's answer keys by it (Brain._answers_prompt).
            self.on_user_input(kind, keycode, now)

    def idle_for(self) -> float:
        if self.last_user_input is None:
            return float("inf")
        return time.monotonic() - self.last_user_input

    def _run(self, run: _TapRun) -> None:
        if sys.platform == "win32":
            try:
                from .interrupt_win import run_hook

                run_hook(self)
            except Exception as exc:
                self.error = f"Windows input monitor failed: {exc}"
                if self._ready.is_set():
                    self.killswitch.trigger(self.error)
                self._ready.set()
            return
        self._run_quartz(run)

    def _run_quartz(self, run: _TapRun) -> None:
        try:
            import Quartz as Q
        except Exception as exc:
            self.error = f"pyobjc Quartz unavailable: {exc}"
            self._ready.set()
            return
        kinds = {
            Q.kCGEventKeyDown: "key_down",
            Q.kCGEventLeftMouseDown: "mouse_down",
            Q.kCGEventRightMouseDown: "mouse_down",
            Q.kCGEventOtherMouseDown: "mouse_down",
            Q.kCGEventScrollWheel: "scroll",
            Q.kCGEventMouseMoved: "mouse_move",
            Q.kCGEventLeftMouseDragged: "mouse_drag",
        }
        mask = 0
        for t in kinds:
            mask |= Q.CGEventMaskBit(t)
        holder: dict = {}

        def callback(proxy, etype, event, refcon):
            if etype in (Q.kCGEventTapDisabledByTimeout, Q.kCGEventTapDisabledByUserInput):
                if holder.get("tap") is not None:
                    Q.CGEventTapEnable(holder["tap"], True)
                return event
            kind = kinds.get(etype)
            if kind:
                tagged = Q.CGEventGetIntegerValueField(event, Q.kCGEventSourceUserData) == OUR_TAG
                keycode = (
                    Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventKeycode) if kind == "key_down" else None
                )
                try:
                    self.handle(kind, keycode, tagged)
                except Exception:
                    pass
            return event

        tap = Q.CGEventTapCreate(
            Q.kCGSessionEventTap, Q.kCGHeadInsertEventTap, Q.kCGEventTapOptionListenOnly, mask, callback, None
        )
        if tap is None:
            self.error = "could not create event tap (grant Input Monitoring to your terminal app)"
            self._ready.set()
            return
        holder["tap"] = tap
        src = Q.CFMachPortCreateRunLoopSource(None, tap, 0)
        loop = Q.CFRunLoopGetCurrent()
        Q.CFRunLoopAddSource(loop, src, Q.kCFRunLoopCommonModes)
        with self._lifecycle:
            if run.stop.is_set():
                # stop() ran while the tap was being made: running a loop now
                # would listen for the life of the process, since nobody is
                # left to stop it.
                self._ready.set()
                return
            run.loop = loop
            self._loop = loop
            Q.CGEventTapEnable(tap, True)
        self._ready.set()
        Q.CFRunLoopRun()
        with self._lifecycle:
            if run.loop is loop:
                run.loop = None
            if self._loop is loop:
                self._loop = None

    def start(self) -> "UserInputMonitor":
        # One tap at a time: a second start() replaces the first instead of
        # leaving it listening, and it reports its own startup result.
        if self._thread is not None and self._thread.is_alive():
            self.stop()
        self.error = None
        self._ready.clear()
        self._loop = None
        run = _TapRun()
        with self._lifecycle:
            self._runs.append(run)
        self._thread = threading.Thread(target=self._run, args=(run,), name="freefall-input-tap", daemon=True)
        self._thread.start()
        if not self._ready.wait(2.0):
            self.error = "input monitor startup timed out"
        return self

    def stop(self) -> None:
        if sys.platform == "win32":
            from .interrupt_win import stop_hook

            stop_hook(self)
            return
        # Like stop_hook on Windows: stop every live loop, then wait for the
        # thread and clear it, so no tap outlives the run that started it and a
        # later start() cannot leave two of them listening. A tap thread still
        # making the tap has no loop yet; its own stop flag tells it not to run
        # one, and it stays its own flag even if start() runs again.
        with self._lifecycle:
            runs, self._runs = self._runs, []
            self._loop = None
        loops = [run.loop for run in runs if run.loop is not None]
        for run in runs:
            run.stop.set()
        if loops:
            import Quartz as Q

            for loop in loops:
                Q.CFRunLoopStop(loop)
        thread, self._thread = self._thread, None
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=2.0)
