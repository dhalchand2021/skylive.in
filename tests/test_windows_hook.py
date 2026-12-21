"""Windows low-level input hooks: parsing logic + hook install/stop smoke test.

No user input is synthesized; the hook is installed and immediately removed.
"""

from __future__ import annotations

import sys
import threading
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows-only")


def test_keyboard_event_filtering():
    from freefall._win32 import OUR_TAG
    from freefall.act.interrupt_win import WM_KEYDOWN, WM_SYSKEYDOWN, WM_KEYUP, KBDLLHOOKSTRUCT, key_event

    info = KBDLLHOOKSTRUCT(0x1B, 1, 0, 0, 0)
    assert key_event(WM_KEYDOWN, info) == ("key_down", 0x1B, False)
    assert key_event(WM_SYSKEYDOWN, info) == ("key_down", 0x1B, False)
    assert key_event(WM_KEYUP, info) is None
    info.dwExtraInfo = OUR_TAG
    assert key_event(WM_KEYDOWN, info) == ("key_down", 0x1B, True)


def test_mouse_event_filtering():
    from ctypes import wintypes

    from freefall._win32 import OUR_TAG
    from freefall.act import interrupt_win as I

    info = I.MSLLHOOKSTRUCT(wintypes.POINT(10, 20), 0, 0, 0, 0)
    assert I.mouse_event(I.WM_MOUSEMOVE, info) == ("mouse_move", False, 10.0, 20.0)
    assert I.mouse_event(I.WM_LBUTTONDOWN, info) == ("mouse_down", False)
    assert I.mouse_event(I.WM_RBUTTONDOWN, info) == ("mouse_down", False)
    assert I.mouse_event(I.WM_MBUTTONDOWN, info) == ("mouse_down", False)
    assert I.mouse_event(I.WM_XBUTTONDOWN, info) == ("mouse_down", False)
    assert I.mouse_event(I.WM_MOUSEWHEEL, info) == ("scroll", False)
    assert I.mouse_event(I.WM_MOUSEHWHEEL, info) == ("scroll", False)
    assert I.mouse_event(0x0202, info) is None  # button up: not part of the tap
    info.dwExtraInfo = OUR_TAG
    assert I.mouse_event(I.WM_MOUSEMOVE, info) == ("mouse_move", True, 10.0, 20.0)


def test_monitor_passes_mouse_motion_coordinates_to_tolerance_callback():
    from freefall.act.interrupt import UserInputMonitor
    from freefall.safety.killswitch import KillSwitch

    moves, events = [], []
    mon = UserInputMonitor(KillSwitch(), on_user_input=events.append,
                           on_mouse_move=lambda x, y: moves.append((x, y)))
    mon.handle("mouse_move", None, tagged=False, now=1.0, position=(125.0, -40.0))
    assert moves == [(125.0, -40.0)]
    assert events == []


def test_esc_keycode_is_windows_vk_escape():
    from freefall.act.interrupt import ESC_KEYCODE, UserInputMonitor
    from freefall.safety.killswitch import KillSwitch

    assert ESC_KEYCODE == 0x1B
    ks = KillSwitch()
    mon = UserInputMonitor(ks)
    mon.handle("key_down", ESC_KEYCODE, tagged=False, now=0.0)
    assert not ks.stopped
    mon.handle("key_down", ESC_KEYCODE, tagged=False, now=0.5)
    assert ks.stopped


def test_hooks_install_and_stop_cleanly():
    from freefall.act.interrupt import UserInputMonitor
    from freefall.safety.killswitch import KillSwitch

    mon = UserInputMonitor(KillSwitch()).start()
    try:
        assert mon.error is None
    finally:
        mon.stop()
    assert not mon._thread.is_alive()


def test_stop_during_hook_setup_unwinds_without_pumping_messages(monkeypatch):
    from freefall.act import interrupt_win as hook
    from freefall.act.interrupt import UserInputMonitor
    from freefall.safety.killswitch import KillSwitch

    mon = UserInputMonitor(KillSwitch())
    installed, unhooked, messages = [], [], []

    class User32:
        def PeekMessageW(self, *_args):
            return 0

        def SetWindowsHookExW(self, kind, *_args):
            handle = len(installed) + 1
            installed.append((kind, handle))
            if handle == 1:
                hook.stop_hook(mon)
            return handle

        def UnhookWindowsHookEx(self, handle):
            unhooked.append(handle)
            return 1

        def CallNextHookEx(self, *_args):
            return 0

        def GetMessageW(self, *_args):
            messages.append("called")
            return 0

    class Kernel32:
        def GetModuleHandleW(self, _name):
            return 1

        def GetCurrentThreadId(self):
            return 91

    monkeypatch.setattr(hook, "_api", lambda: (User32(), Kernel32()))

    hook.run_hook(mon)

    assert installed and unhooked == [handle for _kind, handle in installed]
    assert messages == []
    assert getattr(mon, "_hook_thread_id", None) is None
    assert mon._ready.is_set()


def test_stop_hook_preserves_thread_id_for_retry_after_post_failure(monkeypatch):
    from freefall.act import interrupt_win as hook

    class FakeThread:
        alive = True

        def is_alive(self):
            return self.alive

        def join(self, timeout=None):
            return None

    thread = FakeThread()

    class User32:
        def __init__(self):
            self.posts = []

        def PostThreadMessageW(self, *args):
            self.posts.append(args)
            if len(self.posts) == 2:
                thread.alive = False
                return 1
            return 0

    user32 = User32()
    monkeypatch.setattr(hook, "_api", lambda: (user32, object()))
    mon = SimpleNamespace(
        _hook_thread_id=73,
        _thread=thread,
        _stop_requested=threading.Event(),
        _hook_lock=threading.Lock(),
    )

    hook.stop_hook(mon)
    assert len(user32.posts) == 1
    assert mon._hook_thread_id == 73

    hook.stop_hook(mon)
    assert len(user32.posts) == 2
    assert mon._hook_thread_id is None


def test_start_timeout_stops_a_late_hook_thread(monkeypatch):
    import freefall.act.interrupt as interrupt
    from freefall.act.interrupt import UserInputMonitor
    from freefall.safety.killswitch import KillSwitch

    entered, release, observed = threading.Event(), threading.Event(), []

    def late_run_hook(monitor):
        entered.set()
        assert release.wait(3)
        observed.append(monitor._stop_requested.is_set())

    class TimedOutReady:
        def wait(self, timeout):
            return False

        def set(self):
            pass

    monkeypatch.setattr("freefall.act.interrupt_win.run_hook", late_run_hook)
    mon = UserInputMonitor(KillSwitch())
    mon._ready = TimedOutReady()

    mon.start()
    assert entered.wait(2)
    release.set()
    mon._thread.join(2)

    assert not mon._thread.is_alive()
    assert observed == [True]
    assert mon.error == "input monitor startup timed out"
