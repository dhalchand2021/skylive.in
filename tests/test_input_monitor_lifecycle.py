"""The macOS input tap: one per run, and gone when the run is.

Quartz is faked here (no event tap is created and no input is synthesized), so
the thread and run-loop lifetime of `UserInputMonitor` is exercised on any OS.
"""

from __future__ import annotations

import sys
import threading
import time
import types

import pytest

from freefall.act.interrupt import UserInputMonitor
from freefall.safety.killswitch import KillSwitch


class FakeQuartz(types.ModuleType):
    """The Quartz surface interrupt.py uses, with a run loop that blocks until
    CFRunLoopStop is called for it, as the real one does."""

    kCGEventKeyDown = 10
    kCGEventLeftMouseDown = 1
    kCGEventRightMouseDown = 3
    kCGEventOtherMouseDown = 25
    kCGEventScrollWheel = 22
    kCGEventMouseMoved = 5
    kCGEventLeftMouseDragged = 6
    kCGSessionEventTap = 1
    kCGHeadInsertEventTap = 0
    kCGEventTapOptionListenOnly = 1
    kCFRunLoopCommonModes = "kCFRunLoopCommonModes"
    kCGEventSourceUserData = 42
    kCGKeyboardEventKeycode = 9

    def __init__(self, tap_gate: threading.Event | None = None):
        super().__init__("Quartz")
        self.tap_gate = tap_gate
        self.tap_ok = True
        self.tap_started = threading.Event()
        self.loops: list[object] = []
        self.stopped: list[object] = []
        self.ran: list[object] = []
        self._wake: dict[int, threading.Event] = {}
        self._guard = threading.Lock()

    # -- tap
    def CGEventTapCreate(self, *_args):
        self.tap_started.set()
        if self.tap_gate is not None:
            self.tap_gate.wait(5.0)
        return object() if self.tap_ok else None

    def CGEventTapEnable(self, tap, flag):
        return None

    def CGEventGetIntegerValueField(self, event, field):
        return 0

    # -- run loop, one per thread that asks for one
    def CFRunLoopGetCurrent(self):
        with self._guard:
            loop = object()
            self.loops.append(loop)
            self._wake[id(loop)] = threading.Event()
            return loop

    def CFMachPortCreateRunLoopSource(self, _alloc, tap, _order):
        return object()

    def CFRunLoopAddSource(self, loop, source, mode):
        return None

    def CFRunLoopRun(self):
        with self._guard:
            current = self.loops[-1]
            self.ran.append(current)
            wake = self._wake[id(current)]
        wake.wait(5.0)

    def CFRunLoopStop(self, loop):
        with self._guard:
            self.stopped.append(loop)
            wake = self._wake.get(id(loop))
        if wake is not None:
            wake.set()

    def CGEventMaskBit(self, etype):
        return 1 << etype


def install(monkeypatch, quartz: FakeQuartz) -> FakeQuartz:
    monkeypatch.setitem(sys.modules, "Quartz", quartz)
    monkeypatch.setattr(sys, "platform", "darwin")
    return quartz


def test_stop_while_the_tap_is_being_made_ends_the_tap_thread(monkeypatch):
    """A stop that lands before the run loop exists must not leave a tap thread
    running a loop nobody will stop."""
    gate = threading.Event()
    quartz = install(monkeypatch, FakeQuartz(tap_gate=gate))
    monitor = UserInputMonitor(KillSwitch())

    starter = threading.Thread(target=monitor.start, daemon=True)
    starter.start()
    assert quartz.tap_started.wait(5.0)

    stopper = threading.Thread(target=monitor.stop, daemon=True)
    stopper.start()
    deadline = time.monotonic() + 5.0
    while not monitor._runs and time.monotonic() < deadline:
        time.sleep(0.001)
    gate.set()  # the tap is made after the stop

    stopper.join(5.0)
    starter.join(5.0)
    assert not stopper.is_alive()
    assert not starter.is_alive()
    assert quartz.ran == [], "a run loop started after stop() and nothing would stop it"
    assert monitor._thread is None
    assert monitor._loop is None


def test_a_tap_left_over_from_an_earlier_start_never_runs_a_loop(monkeypatch):
    """A tap thread can outlive the stop() that asked it to end.

    It is still making its tap when the join gives up, and start() runs again
    before it finishes. Its stop flag has to stay its own: cleared by the second
    start(), it would run a loop that nobody is left to stop, and two taps would
    be listening for the life of the process.
    """
    gate = threading.Event()
    quartz = install(monkeypatch, FakeQuartz(tap_gate=gate))
    monitor = UserInputMonitor(KillSwitch())

    first = threading.Thread(target=monitor.start, daemon=True)
    first.start()
    assert quartz.tap_started.wait(5.0)

    stopper = threading.Thread(target=monitor.stop, daemon=True)
    stopper.start()
    stopper.join(5.0)  # the join times out: the first tap is still being made
    assert not stopper.is_alive() and monitor._thread is None

    second = threading.Thread(target=monitor.start, daemon=True)
    second.start()
    gate.set()  # both tap threads get past the tap
    first.join(5.0)
    second.join(5.0)

    assert not first.is_alive() and not second.is_alive()
    assert len(quartz.ran) == 1, "the tap from the earlier start ran a loop nobody would stop"
    assert monitor._loop is quartz.ran[0], "the run loop belongs to the second start"
    monitor.stop()


def test_stop_joins_the_tap_thread(monkeypatch):
    """After stop() the tap thread has finished: no listener outlives the run."""
    quartz = install(monkeypatch, FakeQuartz())
    monitor = UserInputMonitor(KillSwitch()).start()
    assert quartz.ran, "the run loop never started"
    thread = monitor._thread
    assert thread is not None and thread.is_alive()

    monitor.stop()

    assert quartz.stopped, "stop() did not stop the run loop"
    assert not thread.is_alive(), "the tap thread was still listening after stop()"
    assert monitor._thread is None
    assert monitor._loop is None
    monitor.stop()  # idempotent


def test_a_restart_waits_for_its_own_tap_and_reports_its_failure(monkeypatch):
    """A second start() must wait for the tap it is making, not return on the
    success the first one left behind, so a tap it could not make is reported."""
    quartz = install(monkeypatch, FakeQuartz())
    monitor = UserInputMonitor(KillSwitch()).start()
    assert monitor.error is None
    monitor.stop()

    gate = threading.Event()
    quartz.tap_gate = gate
    quartz.tap_ok = False
    done = threading.Event()

    def restart() -> None:
        monitor.start()
        done.set()

    threading.Thread(target=restart, daemon=True).start()
    assert quartz.tap_started.wait(5.0)
    assert not done.wait(0.2), "start() returned while its own tap was still being made"
    gate.set()
    assert done.wait(5.0)
    assert monitor.error == "could not create event tap (grant Input Monitoring to your terminal app)"
    assert quartz.ran == [quartz.loops[0]], "a loop ran for a tap that was never made"
    monitor.stop()


def test_a_second_start_clears_the_previous_error(monkeypatch):
    """A start that works must not keep reporting the failure of the one before."""
    quartz = install(monkeypatch, FakeQuartz())
    quartz.tap_ok = False
    monitor = UserInputMonitor(KillSwitch()).start()
    assert monitor.error is not None
    monitor.stop()

    quartz.tap_ok = True
    monitor.start()
    assert monitor.error is None
    monitor.stop()


@pytest.mark.parametrize("stop_first", [True, False])
def test_one_tap_per_start(monkeypatch, stop_first):
    """Two runs in one process leave one tap each, never two at once."""
    install(monkeypatch, FakeQuartz())
    monitor = UserInputMonitor(KillSwitch())
    monitor.start()
    first = monitor._thread
    if stop_first:
        monitor.stop()
    monitor.start()
    second = monitor._thread
    assert second is not None
    assert second is not first
    assert not first.is_alive()
    monitor.stop()
