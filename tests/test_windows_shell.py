"""Tests for the Windows tray + global hotkey shell.

Routing and parsing tests run on every platform. Windows integration tests
install and immediately remove the tray icon, hidden window, and hotkey; they
never synthesize keyboard or mouse input.
"""
from __future__ import annotations

import ctypes
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from freefall import windows_shell as shell_mod


def _wait_for_no_shell_thread(timeout: float = 2.0) -> list[threading.Thread]:
    deadline = time.monotonic() + timeout
    while True:
        alive = [
            thread
            for thread in threading.enumerate()
            if thread.name == "freefall-windows-shell" and thread.is_alive()
        ]
        if not alive or time.monotonic() >= deadline:
            return alive
        time.sleep(0.01)


def test_default_hotkey_is_ctrl_alt_space_not_ime_ctrl_space():
    assert shell_mod.DEFAULT_HOTKEY == "Ctrl+Alt+Space"
    spec = shell_mod.parse_hotkey(shell_mod.DEFAULT_HOTKEY)
    assert spec == shell_mod.DEFAULT_HOTKEY_SPEC
    assert spec.modifiers == shell_mod.MOD_CONTROL | shell_mod.MOD_ALT | shell_mod.MOD_NOREPEAT
    assert spec.modifiers & shell_mod.MOD_CONTROL
    assert spec.modifiers & shell_mod.MOD_ALT
    assert spec.modifiers != shell_mod.MOD_CONTROL  # avoids IME Ctrl+Space
    assert spec.vk == shell_mod.VK_SPACE
    assert spec.label == "Ctrl+Alt+Space"


def test_available_requires_a_running_tray_icon(monkeypatch):
    shell = shell_mod.NativeShell(lambda _action: None)
    assert shell.available is False

    class LiveThread:
        def is_alive(self):
            return True

    shell._thread = LiveThread()
    shell._running = True
    shell._tray_added = True
    assert shell.available is True

    shell._tray_added = False
    assert shell.available is False


def test_parse_hotkey_normalizes_and_rejects_invalid_specs():
    assert shell_mod.parse_hotkey("ctrl + alt + space") == shell_mod.DEFAULT_HOTKEY_SPEC
    assert shell_mod.parse_hotkey("shift+win+f12") == shell_mod.Hotkey(
        modifiers=shell_mod.MOD_SHIFT | shell_mod.MOD_WIN | shell_mod.MOD_NOREPEAT,
        vk=0x7B,
        label="Shift+Win+F12",
    )
    assert shell_mod.parse_hotkey("Control+Q").modifiers == (
        shell_mod.MOD_CONTROL | shell_mod.MOD_NOREPEAT
    )
    assert shell_mod.parse_hotkey("Alt+Ctrl+9").vk == ord("9")

    custom = shell_mod.Hotkey(shell_mod.MOD_CONTROL | shell_mod.MOD_NOREPEAT, ord("K"), "Ctrl+K")
    assert shell_mod.parse_hotkey(custom) is custom

    for bad in ("", "   ", "Ctrl+", "+Space", "Ctrl+Alt", "Ctrl+Alt+Space+Enter", "Ctrl+Bogus", "F25"):
        with pytest.raises(ValueError):
            shell_mod.parse_hotkey(bad)
    with pytest.raises(ValueError):
        shell_mod.parse_hotkey(42)  # type: ignore[arg-type]


def test_tray_messages_route_left_click_double_click_and_context_menu():
    assert shell_mod.tray_message_action(shell_mod.WM_LBUTTONUP) == "show"
    assert shell_mod.tray_message_action(shell_mod.WM_LBUTTONDBLCLK) == "show"
    assert shell_mod.tray_message_action(shell_mod.WM_RBUTTONUP) == "menu"
    assert shell_mod.tray_message_action(shell_mod.WM_CONTEXTMENU) == "menu"
    assert shell_mod.tray_message_action(0x0200) is None  # mouse move
    assert shell_mod.tray_message_action(0x0204) is None  # right button down


def test_menu_items_and_callback_events_match_contract():
    assert shell_mod.MENU_ITEMS == (
        (shell_mod.MENU_SHOW, "Show Freefall"),
        (shell_mod.MENU_STOP, "Stop task"),
        (shell_mod.MENU_QUIT, "Quit"),
    )
    assert shell_mod.menu_command_event(shell_mod.MENU_SHOW) == "show"
    assert shell_mod.menu_command_event(shell_mod.MENU_STOP) == "stop"
    assert shell_mod.menu_command_event(shell_mod.MENU_QUIT) == "quit"
    assert shell_mod.menu_command_event(0) is None
    assert shell_mod.menu_command_event(99) is None
    assert shell_mod.EVENTS == frozenset(("show", "stop", "quit", "talk.start", "talk.end"))


def test_native_shell_requires_callable_callback():
    with pytest.raises(TypeError):
        shell_mod.NativeShell(None)  # type: ignore[arg-type]


def test_non_windows_start_returns_displayable_error(monkeypatch):
    monkeypatch.setattr(shell_mod.sys, "platform", "linux")
    shell = shell_mod.NativeShell(lambda _event: None)
    assert shell.start() is False
    assert shell.running is False
    assert shell.hotkey_registered is False
    assert shell.error == shell.status
    assert "Windows" in shell.status
    shell.stop()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only")
def test_win32_64bit_structures_and_signatures():
    api = shell_mod._load_win32_api()
    pointer_size = ctypes.sizeof(ctypes.c_void_p)
    expected_nid_size = 976 if pointer_size == 8 else 956
    expected_wc_size = 80 if pointer_size == 8 else 48
    assert ctypes.sizeof(shell_mod.NOTIFYICONDATAW) == expected_nid_size
    assert ctypes.sizeof(shell_mod.WNDCLASSEXW) == expected_wc_size
    if pointer_size == 8:
        assert shell_mod.NOTIFYICONDATAW.hWnd.offset == 8
        assert shell_mod.NOTIFYICONDATAW.hIcon.offset == 32
        assert shell_mod.NOTIFYICONDATAW.hBalloonIcon.offset == 968
        assert ctypes.sizeof(shell_mod.LRESULT) == 8
        assert ctypes.sizeof(shell_mod.UINT_PTR) == 8

    assert api.user32.RegisterHotKey.argtypes[0] is shell_mod.wintypes.HWND
    assert api.user32.RegisterHotKey.argtypes[1] is ctypes.c_int
    assert api.user32.AppendMenuW.argtypes[2] is shell_mod.UINT_PTR
    assert api.user32.DefWindowProcW.restype is shell_mod.LRESULT
    assert api.shell32.Shell_NotifyIconW.argtypes[1] == ctypes.POINTER(
        shell_mod.NOTIFYICONDATAW
    )


class _FakeShell32:
    """Records Shell_NotifyIconW calls while real Win32 window/hotkey APIs run."""

    def __init__(self, *, fail_add: bool = False) -> None:
        self.calls: list[int] = []
        self.notifications: list[tuple[int, int, int, int, int, str]] = []
        self.fail_add = fail_add

    def Shell_NotifyIconW(self, message, nid_pointer) -> int:
        message = int(message)
        self.calls.append(message)
        if message == shell_mod.NIM_ADD and self.fail_add:
            ctypes.set_last_error(5)  # ERROR_ACCESS_DENIED
            return 0
        nid = ctypes.cast(
            nid_pointer,
            ctypes.POINTER(shell_mod.NOTIFYICONDATAW),
        ).contents
        self.notifications.append(
            (
                message,
                int(nid.uID),
                int(nid.uFlags),
                int(nid.uCallbackMessage),
                int(nid.hIcon or 0),
                nid.szTip,
            )
        )
        return 1


def _install_fake_tray(
    monkeypatch,
    *,
    fail_add: bool = False,
) -> tuple[shell_mod._Win32API, _FakeShell32]:
    real = shell_mod._load_win32_api()
    fake_shell = _FakeShell32(fail_add=fail_add)
    fake_api = shell_mod._Win32API(
        user32=real.user32,
        shell32=fake_shell,  # type: ignore[arg-type]
        kernel32=real.kernel32,
    )
    monkeypatch.setattr(shell_mod, "_load_win32_api", lambda: fake_api)
    return fake_api, fake_shell


def _has_running_taskbar() -> bool:
    if sys.platform != "win32":
        return False
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
    user32.FindWindowW.restype = ctypes.c_void_p
    return bool(user32.FindWindowW("Shell_TrayWnd", None))


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only")
def test_native_shell_lifecycle_and_message_routing_without_os_input(monkeypatch):
    fake_api, fake_shell = _install_fake_tray(monkeypatch)
    events: list[str] = []
    delivered = threading.Event()
    stop_seen = threading.Event()
    quit_seen = threading.Event()
    shell: shell_mod.NativeShell

    def on_event(event: str) -> None:
        events.append(event)
        if len(events) >= 3:
            delivered.set()
        if event == "stop":
            stop_seen.set()
        elif event == "quit":
            quit_seen.set()
            # A real callback may request shutdown directly; stop() must not
            # join the thread that is currently dispatching the callback.
            shell.stop()

    shell = shell_mod.NativeShell(on_event, talk_hotkey="Ctrl+Alt+Shift+F24")
    try:
        assert shell.start() is True
        assert shell.running is True
        assert shell.hotkey_registered is True
        assert shell.error is None
        assert shell._hwnd

        assert fake_shell.calls == [shell_mod.NIM_ADD]
        (
            add_message,
            icon_id,
            flags,
            callback_message,
            icon_handle,
            tooltip,
        ) = fake_shell.notifications[0]
        assert add_message == shell_mod.NIM_ADD
        assert icon_id == shell_mod.TRAY_ICON_ID
        assert flags == shell_mod.NIF_MESSAGE | shell_mod.NIF_ICON | shell_mod.NIF_TIP
        assert callback_message == shell_mod.TRAY_CALLBACK_MESSAGE
        assert icon_handle
        assert tooltip == "Freefall"

        # The real RegisterHotKey reservation must currently be owned.
        ctypes.set_last_error(0)
        assert not fake_api.user32.RegisterHotKey(
            None,
            0x7F02,
            shell.hotkey.modifiers,
            shell.hotkey.vk,
        )
        assert ctypes.get_last_error() == shell_mod.ERROR_HOTKEY_ALREADY_REGISTERED

        # Post the same internal messages the tray/hotkey layer would receive;
        # no keyboard or mouse input is synthesized.
        ctypes.set_last_error(0)
        assert fake_api.user32.PostMessageW(
            shell._hwnd,
            shell_mod.TRAY_CALLBACK_MESSAGE,
            shell_mod.TRAY_ICON_ID,
            shell_mod.WM_LBUTTONUP,
        )
        assert fake_api.user32.PostMessageW(
            shell._hwnd,
            shell_mod.TRAY_CALLBACK_MESSAGE,
            shell_mod.TRAY_ICON_ID,
            shell_mod.WM_LBUTTONDBLCLK,
        )
        assert fake_api.user32.PostMessageW(
            shell._hwnd,
            shell_mod.WM_HOTKEY,
            shell_mod.HOTKEY_ID,
            0,
        )
        assert delivered.wait(2.0)
        assert events == ["show", "show", "show"]

        shell._show_tray_menu = lambda _api, _hwnd: "stop"
        assert fake_api.user32.PostMessageW(
            shell._hwnd,
            shell_mod.TRAY_CALLBACK_MESSAGE,
            shell_mod.TRAY_ICON_ID,
            shell_mod.WM_RBUTTONUP,
        )
        assert stop_seen.wait(2.0)
        assert shell.running is True
        assert events == ["show", "show", "show", "stop"]

        shell._show_tray_menu = lambda _api, _hwnd: "quit"
        assert fake_api.user32.PostMessageW(
            shell._hwnd,
            shell_mod.TRAY_CALLBACK_MESSAGE,
            shell_mod.TRAY_ICON_ID,
            shell_mod.WM_CONTEXTMENU,
        )
        assert quit_seen.wait(2.0)
        assert _wait_for_no_shell_thread() == []
        assert shell.running is False
        assert shell.hotkey_registered is False
        assert shell.status == "Stopped"
        assert shell.error is None
        assert events == ["show", "show", "show", "stop", "quit"]
        assert fake_shell.calls == [shell_mod.NIM_ADD, shell_mod.NIM_DELETE]

        # The real global hotkey was released by stop().
        ctypes.set_last_error(0)
        assert fake_api.user32.RegisterHotKey(
            None,
            0x7F02,
            shell.hotkey.modifiers,
            shell.hotkey.vk,
        )
        assert fake_api.user32.UnregisterHotKey(None, 0x7F02)
    finally:
        shell.stop()

    assert _wait_for_no_shell_thread() == []


class _FakeMenuUser32:
    """Minimal menu API double; no popup is displayed and no input is sent."""

    def __init__(self, choice: int) -> None:
        self.choice = choice
        self.items: list[tuple[int, int, int, str]] = []
        self.track_args: tuple | None = None
        self.post_args: tuple[int, int, int, int] | None = None
        self.destroyed: list[int] = []

    def CreatePopupMenu(self):
        return 0x1111

    def AppendMenuW(self, menu, flags, command_id, label):
        self.items.append((int(menu), int(flags), int(command_id), label))
        return 1

    def GetCursorPos(self, point_pointer):
        point_pointer._obj.x = 12
        point_pointer._obj.y = 34
        return 1

    def SetForegroundWindow(self, hwnd):
        return 1

    def TrackPopupMenu(self, menu, flags, x, y, reserved, hwnd, rect):
        self.track_args = (int(menu), int(flags), int(x), int(y), int(reserved), hwnd)
        return self.choice

    def PostMessageW(self, hwnd, message, wparam, lparam):
        self.post_args = (int(hwnd), int(message), int(wparam), int(lparam))
        return 1

    def DestroyMenu(self, menu):
        self.destroyed.append(int(menu))
        return 1


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only")
@pytest.mark.parametrize(
    ("choice", "expected"),
    [
        (shell_mod.MENU_SHOW, "show"),
        (shell_mod.MENU_STOP, "stop"),
        (shell_mod.MENU_QUIT, "quit"),
        (0, None),
    ],
)
def test_right_click_menu_builds_exact_items_and_maps_selection(choice, expected):
    fake_user32 = _FakeMenuUser32(choice)
    shell = shell_mod.NativeShell(lambda _event: None)
    selected = shell._show_tray_menu(SimpleNamespace(user32=fake_user32), 0x2222)

    assert selected == expected
    assert [(cmd, label) for _menu, _flags, cmd, label in fake_user32.items] == list(
        shell_mod.MENU_ITEMS
    )
    assert all(flags == shell_mod.MF_STRING for _menu, flags, _cmd, _label in fake_user32.items)
    assert fake_user32.track_args == (
        0x1111,
        shell_mod.TPM_RIGHTBUTTON | shell_mod.TPM_RETURNCMD | shell_mod.TPM_NONOTIFY,
        12,
        34,
        0,
        0x2222,
    )
    assert fake_user32.post_args == (0x2222, shell_mod.WM_NULL, 0, 0)
    assert fake_user32.destroyed == [0x1111]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only")
def test_native_shell_installs_immediately_unloads_and_restarts_without_input():
    if not _has_running_taskbar():
        pytest.skip("Windows Explorer taskbar is not running in this session")
    events: list[str] = []
    shown = threading.Event()

    def on_event(event: str) -> None:
        events.append(event)
        if event == "show":
            shown.set()

    shell = shell_mod.NativeShell(on_event, talk_hotkey="Ctrl+Alt+Shift+F24")
    try:
        assert shell.start() is True
        assert shell.running is True
        assert shell.hotkey_registered is True
        assert shell.error is None
        assert "registered" in shell.status.lower()

        # Internal window messages exercise dispatch without synthesizing input.
        api = shell_mod._load_win32_api()
        assert shell._hwnd
        ctypes.set_last_error(0)
        assert api.user32.PostMessageW(
            shell._hwnd,
            shell_mod.TRAY_CALLBACK_MESSAGE,
            shell_mod.TRAY_ICON_ID,
            shell_mod.WM_LBUTTONUP,
        )
        assert shown.wait(2.0)
        assert events == ["show"]

        shell.stop()
        assert shell.running is False
        assert shell.hotkey_registered is False
        assert shell.status == "Stopped"
        assert shell.error is None
        assert _wait_for_no_shell_thread() == []

        # Restarting verifies the class, window, icon, and hotkey were released.
        assert shell.start() is True
        assert shell.running is True
        assert shell.hotkey_registered is True
    finally:
        shell.stop()

    assert shell.running is False
    assert shell.hotkey_registered is False
    assert shell.error is None
    assert _wait_for_no_shell_thread() == []
    shell.stop()  # idempotent


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only")
def test_hotkey_registration_failure_reports_status_and_cleans_up(monkeypatch):
    fake_api, fake_shell = _install_fake_tray(monkeypatch)
    custom = "Ctrl+Alt+Shift+F12"
    spec = shell_mod.parse_hotkey(custom)
    reservation_id = 0x7F01

    # Reserve the shortcut on this test thread so NativeShell cannot register it.
    ctypes.set_last_error(0)
    reserved = fake_api.user32.RegisterHotKey(
        None,
        reservation_id,
        spec.modifiers,
        spec.vk,
    )
    if not reserved:
        pytest.skip("could not reserve Ctrl+Alt+Shift+F12 for the failure test")

    events: list[str] = []
    shell = shell_mod.NativeShell(events.append, hotkey=custom, talk_hotkey="Ctrl+Alt+Shift+F24")
    try:
        assert shell.start() is False
        assert shell.running is False
        assert shell.hotkey_registered is False
        assert shell.error is not None
        assert "hotkey" in shell.status.lower()
        assert custom in shell.status
        assert "1409" in shell.status or "already in use" in shell.status.lower()
        assert fake_shell.calls == [shell_mod.NIM_ADD, shell_mod.NIM_DELETE]
        assert _wait_for_no_shell_thread() == []
    finally:
        ctypes.set_last_error(0)
        assert fake_api.user32.UnregisterHotKey(None, reservation_id)
        shell.stop()

    # A failed start must have rolled back its class/window/tray before retry.
    assert shell.start() is True
    assert shell.running is True
    shell.stop()
    assert shell.running is False
    assert shell.error is None
    assert fake_shell.calls == [
        shell_mod.NIM_ADD,
        shell_mod.NIM_DELETE,
        shell_mod.NIM_ADD,
        shell_mod.NIM_DELETE,
    ]
    assert _wait_for_no_shell_thread() == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only")
def test_tray_add_failure_reports_status_cleans_up_and_allows_retry(monkeypatch):
    fake_api, fake_shell = _install_fake_tray(monkeypatch, fail_add=True)
    shell = shell_mod.NativeShell(lambda _event: None, talk_hotkey="Ctrl+Alt+Shift+F24")

    assert shell.start() is False
    assert shell.running is False
    assert shell.hotkey_registered is False
    assert shell.error == shell.status
    assert "Shell_NotifyIconW(NIM_ADD)" in shell.status
    assert "failed" in shell.status.lower()
    assert fake_shell.calls == [shell_mod.NIM_ADD]
    assert _wait_for_no_shell_thread() == []

    # Neither the hotkey nor the window class may remain reserved after failure.
    ctypes.set_last_error(0)
    assert fake_api.user32.RegisterHotKey(
        None,
        0x7F03,
        shell.hotkey.modifiers,
        shell.hotkey.vk,
    )
    assert fake_api.user32.UnregisterHotKey(None, 0x7F03)

    fake_shell.fail_add = False
    assert shell.start() is True
    assert shell.running is True
    assert shell.error is None
    shell.stop()
    assert fake_shell.calls == [
        shell_mod.NIM_ADD,
        shell_mod.NIM_ADD,
        shell_mod.NIM_DELETE,
    ]
    assert _wait_for_no_shell_thread() == []


def test_push_to_talk_default_is_distinct_and_uses_event_contract():
    spec = shell_mod.parse_hotkey(shell_mod.DEFAULT_TALK_HOTKEY)
    assert shell_mod.DEFAULT_TALK_HOTKEY == "Ctrl+Alt+V"
    assert spec.modifiers == shell_mod.MOD_CONTROL | shell_mod.MOD_ALT | shell_mod.MOD_NOREPEAT
    assert spec.vk == ord("V")
    assert shell_mod.EVENT_TALK_START == "talk.start"
    assert shell_mod.EVENT_TALK_END == "talk.end"
    assert shell_mod.DEFAULT_HOTKEY_SPEC.vk != spec.vk


def test_push_to_talk_rejects_collision_with_show_shortcut():
    with pytest.raises(ValueError, match="must differ"):
        shell_mod.NativeShell(lambda _event: None, hotkey="Ctrl+Alt+V", talk_hotkey="Ctrl+Alt+V")


@pytest.mark.parametrize("released", [shell_mod.VK_LCONTROL, shell_mod.VK_LMENU, ord("V")])
def test_push_to_talk_emits_start_once_and_end_when_chord_key_releases(released):
    events = []
    states = {
        shell_mod.VK_LCONTROL: 0x8000,
        shell_mod.VK_RCONTROL: 0,
        shell_mod.VK_LMENU: 0x8000,
        shell_mod.VK_RMENU: 0,
        ord("V"): 0x8000,
    }
    calls = []

    class User32:
        def GetAsyncKeyState(self, vk):
            calls.append(vk)
            return states.get(vk, 0)

        def DefWindowProcW(self, *_args):
            return 0

    shell = shell_mod.NativeShell(events.append)
    shell._api = SimpleNamespace(user32=User32())
    shell._talk_hotkey_registered = True
    try:
        shell._window_proc(None, shell_mod.WM_HOTKEY, shell_mod.TALK_HOTKEY_ID, 0)
        shell._window_proc(None, shell_mod.WM_HOTKEY, shell_mod.TALK_HOTKEY_ID, 0)
        assert events == ["talk.start"]
        shell._window_proc(None, shell_mod.WM_TIMER, shell_mod.TALK_TIMER_ID, 0)
        assert events == ["talk.start"]
        assert calls  # release tracking polls asynchronously from message dispatch
        states[released] = 0
        shell._window_proc(None, shell_mod.WM_TIMER, shell_mod.TALK_TIMER_ID, 0)
        assert events == ["talk.start", "talk.end"]
        shell._window_proc(None, shell_mod.WM_TIMER, shell_mod.TALK_TIMER_ID, 0)
        assert events == ["talk.start", "talk.end"]
    finally:
        shell._api = None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only")
def test_talk_hotkey_reservation_failure_releases_show_and_tray(monkeypatch):
    api, fake_tray = _install_fake_tray(monkeypatch)
    talk = shell_mod.parse_hotkey("Ctrl+Alt+Shift+F11")
    reservation = 0x7F12
    if not api.user32.RegisterHotKey(None, reservation, talk.modifiers, talk.vk):
        pytest.skip("test talk shortcut is already in use")
    shell = shell_mod.NativeShell(lambda _event: None, talk_hotkey=talk)
    try:
        assert shell.start() is False
        assert not shell.available
        assert not shell.running
        assert not shell.hotkey_registered
        assert not shell.talk_hotkey_registered
        assert talk.label in shell.status
        assert "1409" in shell.status
        assert fake_tray.calls == [shell_mod.NIM_ADD, shell_mod.NIM_DELETE]
        assert api.user32.RegisterHotKey(None, 0x7F13, shell.hotkey.modifiers, shell.hotkey.vk)
        assert api.user32.UnregisterHotKey(None, 0x7F13)
    finally:
        api.user32.UnregisterHotKey(None, reservation)
        shell.stop()
    assert _wait_for_no_shell_thread() == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only")
def test_timer_registration_failure_unwinds_both_hotkeys(monkeypatch):
    api, fake_tray = _install_fake_tray(monkeypatch)

    class User32:
        def __getattr__(self, name):
            return getattr(api.user32, name)

        def SetTimer(self, *_args):
            ctypes.set_last_error(5)
            return 0

    failed_api = SimpleNamespace(user32=User32(), shell32=api.shell32, kernel32=api.kernel32)
    monkeypatch.setattr(shell_mod, "_load_win32_api", lambda: failed_api)
    shell = shell_mod.NativeShell(lambda _event: None, talk_hotkey="Ctrl+Alt+Shift+F24")
    try:
        assert shell.start() is False
        assert "SetTimer" in shell.status
        assert not shell.available
        assert not shell.hotkey_registered
        assert not shell.talk_hotkey_registered
        assert fake_tray.calls == [shell_mod.NIM_ADD, shell_mod.NIM_DELETE]
        for identifier, spec in ((0x7F14, shell.hotkey), (0x7F15, shell.talk_hotkey)):
            assert api.user32.RegisterHotKey(None, identifier, spec.modifiers, spec.vk)
            assert api.user32.UnregisterHotKey(None, identifier)
    finally:
        shell.stop()
    assert _wait_for_no_shell_thread() == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only")
def test_stop_during_talk_emits_exactly_one_end_and_unregisters_talk(monkeypatch):
    api, _fake_tray = _install_fake_tray(monkeypatch)
    started = threading.Event()
    events = []

    def callback(event):
        events.append(event)
        if event == "talk.start":
            started.set()

    shell = shell_mod.NativeShell(callback, talk_hotkey="Ctrl+Alt+Shift+F24")
    try:
        assert shell.start()
        assert shell.talk_hotkey_registered
        assert shell.available
        assert api.user32.PostMessageW(shell._hwnd, shell_mod.WM_HOTKEY, shell_mod.TALK_HOTKEY_ID, 0)
        assert started.wait(1)
        shell.stop()
        assert events == ["talk.start", "talk.end"]
        assert not shell.available
        assert not shell.talk_hotkey_registered
        assert api.user32.RegisterHotKey(None, 0x7F16, shell.talk_hotkey.modifiers, shell.talk_hotkey.vk)
        assert api.user32.UnregisterHotKey(None, 0x7F16)
    finally:
        shell.stop()
    assert _wait_for_no_shell_thread() == []
