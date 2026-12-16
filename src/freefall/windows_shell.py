"""Native Windows system tray icon and global show hotkey via ``ctypes``.

``NativeShell`` owns a hidden message-only-style top-level window on a
background thread, a ``Shell_NotifyIconW`` icon, and a ``RegisterHotKey``
global hotkey (``Ctrl+Alt+Space`` by default so it does not collide with the
Windows IME shortcut ``Ctrl+Space``).

Push-to-talk defaults to Ctrl+Alt+V and uses a 20 ms window timer to track
release without blocking tray messages. The callback is invoked on the shell thread and receives only the strings
``"show"``, ``"stop"``, ``"quit"``, ``"talk.start"``, and ``"talk.end"``. This module deliberately does not
import or manipulate Tk; GUI callers should forward those strings to their
own thread-safe queue and process them on the UI thread.
"""
from __future__ import annotations

import ctypes
import itertools
import os
import sys
import threading
from dataclasses import dataclass
from typing import Callable

# Modifier flags for RegisterHotKey.
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

# Virtual-key codes used by the hotkey parser.
VK_BACK = 0x08
VK_TAB = 0x09
VK_RETURN = 0x0D
VK_ESCAPE = 0x1B
VK_SPACE = 0x20
VK_PRIOR = 0x21
VK_NEXT = 0x22
VK_END = 0x23
VK_HOME = 0x24
VK_LEFT = 0x25
VK_UP = 0x26
VK_RIGHT = 0x27
VK_DOWN = 0x28
VK_INSERT = 0x2D
VK_DELETE = 0x2E
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_LSHIFT = 0xA0
VK_RSHIFT = 0xA1
VK_LCONTROL = 0xA2
VK_RCONTROL = 0xA3
VK_LMENU = 0xA4
VK_RMENU = 0xA5
VK_LWIN = 0x5B
VK_RWIN = 0x5C

# Win32 window and tray messages.
WM_NULL = 0x0000
WM_QUIT = 0x0012
WM_CONTEXTMENU = 0x007B
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_HOTKEY = 0x0312
WM_TIMER = 0x0113
WM_APP = 0x8000
TRAY_CALLBACK_MESSAGE = WM_APP + 1

# Shell_NotifyIconW constants.
NIM_ADD = 0
NIM_DELETE = 2
NIF_MESSAGE = 0x01
NIF_ICON = 0x02
NIF_TIP = 0x04
IDI_APPLICATION = 32512
TRAY_ICON_ID = 1
HOTKEY_ID = 1
TALK_HOTKEY_ID = 2
TALK_TIMER_ID = 1
TALK_POLL_MS = 20
TRAY_WINDOW_TITLE = "Freefall"

# CreateWindowExW / popup menu constants.
WS_EX_TOOLWINDOW = 0x00000080
MF_STRING = 0x00000000
TPM_RIGHTBUTTON = 0x0002
TPM_NONOTIFY = 0x0080
TPM_RETURNCMD = 0x0100

ERROR_HOTKEY_ALREADY_REGISTERED = 1409

EVENT_SHOW = "show"
EVENT_STOP = "stop"
EVENT_QUIT = "quit"
EVENT_TALK_START = "talk.start"
EVENT_TALK_END = "talk.end"
EVENTS = frozenset((EVENT_SHOW, EVENT_STOP, EVENT_QUIT, EVENT_TALK_START, EVENT_TALK_END))

MENU_SHOW = 1
MENU_STOP = 2
MENU_QUIT = 3
MENU_ITEMS: tuple[tuple[int, str], ...] = (
    (MENU_SHOW, "Show Freefall"),
    (MENU_STOP, "Stop task"),
    (MENU_QUIT, "Quit"),
)
MENU_COMMANDS = {
    MENU_SHOW: EVENT_SHOW,
    MENU_STOP: EVENT_STOP,
    MENU_QUIT: EVENT_QUIT,
}

DEFAULT_HOTKEY = "Ctrl+Alt+Space"
DEFAULT_MODIFIERS = MOD_CONTROL | MOD_ALT | MOD_NOREPEAT
DEFAULT_VK = VK_SPACE

TRAY_SHOW_MESSAGES = frozenset((WM_LBUTTONUP, WM_LBUTTONDBLCLK))
TRAY_MENU_MESSAGES = frozenset((WM_RBUTTONUP, WM_CONTEXTMENU))

_MODIFIER_ALIASES = {
    "ctrl": MOD_CONTROL,
    "control": MOD_CONTROL,
    "alt": MOD_ALT,
    "shift": MOD_SHIFT,
    "win": MOD_WIN,
    "windows": MOD_WIN,
}

_MODIFIER_LABELS: tuple[tuple[int, str], ...] = (
    (MOD_CONTROL, "Ctrl"),
    (MOD_ALT, "Alt"),
    (MOD_SHIFT, "Shift"),
    (MOD_WIN, "Win"),
)

_NAMED_KEYS: dict[str, tuple[int, str]] = {
    "space": (VK_SPACE, "Space"),
    "tab": (VK_TAB, "Tab"),
    "enter": (VK_RETURN, "Enter"),
    "return": (VK_RETURN, "Enter"),
    "esc": (VK_ESCAPE, "Esc"),
    "escape": (VK_ESCAPE, "Esc"),
    "backspace": (VK_BACK, "Backspace"),
    "delete": (VK_DELETE, "Delete"),
    "del": (VK_DELETE, "Delete"),
    "insert": (VK_INSERT, "Insert"),
    "ins": (VK_INSERT, "Insert"),
    "home": (VK_HOME, "Home"),
    "end": (VK_END, "End"),
    "pageup": (VK_PRIOR, "PageUp"),
    "pgup": (VK_PRIOR, "PageUp"),
    "pagedown": (VK_NEXT, "PageDown"),
    "pgdn": (VK_NEXT, "PageDown"),
    "left": (VK_LEFT, "Left"),
    "up": (VK_UP, "Up"),
    "right": (VK_RIGHT, "Right"),
    "down": (VK_DOWN, "Down"),
}


@dataclass(frozen=True)
class Hotkey:
    """A normalized RegisterHotKey specification."""

    modifiers: int
    vk: int
    label: str


def parse_hotkey(value: str | Hotkey) -> Hotkey:
    """Parse a hotkey such as ``"Ctrl+Alt+Space"`` into Win32 constants.

    ``MOD_NOREPEAT`` is always included so holding the shortcut does not flood
    the shell with repeated show events. Parsing is platform independent.
    """
    if isinstance(value, Hotkey):
        return value
    if not isinstance(value, str) or not value.strip():
        raise ValueError("hotkey must be a non-empty string such as 'Ctrl+Alt+Space'")

    modifiers = MOD_NOREPEAT
    key: tuple[int, str] | None = None
    for raw_token in value.split("+"):
        token = raw_token.strip()
        if not token:
            raise ValueError(f"invalid hotkey {value!r}: empty component")
        folded = token.casefold()
        modifier = _MODIFIER_ALIASES.get(folded)
        if modifier is not None:
            modifiers |= modifier
            continue

        parsed_key: tuple[int, str] | None = None
        if len(folded) == 1 and folded.isalnum():
            parsed_key = (ord(folded.upper()), folded.upper())
        elif folded.startswith("f") and folded[1:].isdigit():
            number = int(folded[1:])
            if 1 <= number <= 24:
                parsed_key = (0x70 + number - 1, f"F{number}")
        else:
            parsed_key = _NAMED_KEYS.get(folded)

        if parsed_key is None:
            raise ValueError(f"invalid hotkey {value!r}: unknown key {token!r}")
        if key is not None:
            raise ValueError(f"invalid hotkey {value!r}: more than one non-modifier key")
        key = parsed_key

    if key is None:
        raise ValueError(f"invalid hotkey {value!r}: missing a non-modifier key")

    labels = [label for bit, label in _MODIFIER_LABELS if modifiers & bit]
    labels.append(key[1])
    return Hotkey(modifiers=modifiers, vk=key[0], label="+".join(labels))


DEFAULT_HOTKEY_SPEC = parse_hotkey(DEFAULT_HOTKEY)
DEFAULT_TALK_HOTKEY = "Ctrl+Alt+V"


def tray_message_action(message: int) -> str | None:
    """Return ``"show"``, ``"menu"``, or ``None`` for a tray callback message."""
    if message in TRAY_SHOW_MESSAGES:
        return "show"
    if message in TRAY_MENU_MESSAGES:
        return "menu"
    return None


def menu_command_event(command_id: int) -> str | None:
    """Map a selected popup-menu command id to its callback event."""
    return MENU_COMMANDS.get(command_id)


if sys.platform == "win32":
    from ctypes import wintypes

    LRESULT = ctypes.c_ssize_t
    UINT_PTR = ctypes.c_size_t

    WNDPROC = ctypes.WINFUNCTYPE(
        LRESULT,
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    )

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.UINT),
            ("style", wintypes.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
            ("hIconSm", wintypes.HICON),
        ]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("hWnd", wintypes.HWND),
            ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT),
            ("uCallbackMessage", wintypes.UINT),
            ("hIcon", wintypes.HICON),
            ("szTip", wintypes.WCHAR * 128),
            ("dwState", wintypes.DWORD),
            ("dwStateMask", wintypes.DWORD),
            ("szInfo", wintypes.WCHAR * 256),
            ("uVersion", wintypes.UINT),
            ("szInfoTitle", wintypes.WCHAR * 64),
            ("dwInfoFlags", wintypes.DWORD),
            ("guidItem", GUID),
            ("hBalloonIcon", wintypes.HICON),
        ]

    @dataclass(frozen=True)
    class _Win32API:
        user32: ctypes.WinDLL
        shell32: ctypes.WinDLL
        kernel32: ctypes.WinDLL

    _API_LOCK = threading.Lock()
    _WIN32_API: _Win32API | None = None

    def _load_win32_api() -> _Win32API:
        """Load Win32 DLLs once and install strict 64-bit-safe signatures."""
        global _WIN32_API
        with _API_LOCK:
            if _WIN32_API is not None:
                return _WIN32_API

            user32 = ctypes.WinDLL("user32", use_last_error=True)
            shell32 = ctypes.WinDLL("shell32", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

            user32.LoadIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
            user32.LoadIconW.restype = wintypes.HICON

            user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
            user32.RegisterClassExW.restype = wintypes.ATOM
            user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
            user32.UnregisterClassW.restype = wintypes.BOOL

            user32.CreateWindowExW.argtypes = [
                wintypes.DWORD,
                wintypes.LPCWSTR,
                wintypes.LPCWSTR,
                wintypes.DWORD,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                wintypes.HWND,
                wintypes.HMENU,
                wintypes.HINSTANCE,
                wintypes.LPVOID,
            ]
            user32.CreateWindowExW.restype = wintypes.HWND
            user32.DestroyWindow.argtypes = [wintypes.HWND]
            user32.DestroyWindow.restype = wintypes.BOOL

            user32.DefWindowProcW.argtypes = [
                wintypes.HWND,
                wintypes.UINT,
                wintypes.WPARAM,
                wintypes.LPARAM,
            ]
            user32.DefWindowProcW.restype = LRESULT

            user32.GetMessageW.argtypes = [
                ctypes.POINTER(wintypes.MSG),
                wintypes.HWND,
                wintypes.UINT,
                wintypes.UINT,
            ]
            user32.GetMessageW.restype = wintypes.BOOL
            user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
            user32.TranslateMessage.restype = wintypes.BOOL
            user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
            user32.DispatchMessageW.restype = LRESULT

            user32.PostThreadMessageW.argtypes = [
                wintypes.DWORD,
                wintypes.UINT,
                wintypes.WPARAM,
                wintypes.LPARAM,
            ]
            user32.PostThreadMessageW.restype = wintypes.BOOL
            user32.PostMessageW.argtypes = [
                wintypes.HWND,
                wintypes.UINT,
                wintypes.WPARAM,
                wintypes.LPARAM,
            ]
            user32.PostMessageW.restype = wintypes.BOOL

            user32.RegisterHotKey.argtypes = [
                wintypes.HWND,
                ctypes.c_int,
                wintypes.UINT,
                wintypes.UINT,
            ]
            user32.RegisterHotKey.restype = wintypes.BOOL
            user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
            user32.UnregisterHotKey.restype = wintypes.BOOL

            user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
            user32.GetAsyncKeyState.restype = ctypes.c_short
            user32.SetTimer.argtypes = [wintypes.HWND, UINT_PTR, wintypes.UINT, wintypes.LPVOID]
            user32.SetTimer.restype = UINT_PTR
            user32.KillTimer.argtypes = [wintypes.HWND, UINT_PTR]
            user32.KillTimer.restype = wintypes.BOOL

            user32.CreatePopupMenu.argtypes = []
            user32.CreatePopupMenu.restype = wintypes.HMENU
            user32.AppendMenuW.argtypes = [
                wintypes.HMENU,
                wintypes.UINT,
                UINT_PTR,
                wintypes.LPCWSTR,
            ]
            user32.AppendMenuW.restype = wintypes.BOOL
            user32.DestroyMenu.argtypes = [wintypes.HMENU]
            user32.DestroyMenu.restype = wintypes.BOOL
            user32.TrackPopupMenu.argtypes = [
                wintypes.HMENU,
                wintypes.UINT,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                wintypes.HWND,
                ctypes.POINTER(wintypes.RECT),
            ]
            user32.TrackPopupMenu.restype = wintypes.BOOL
            user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
            user32.GetCursorPos.restype = wintypes.BOOL
            user32.SetForegroundWindow.argtypes = [wintypes.HWND]
            user32.SetForegroundWindow.restype = wintypes.BOOL

            shell32.Shell_NotifyIconW.argtypes = [
                wintypes.DWORD,
                ctypes.POINTER(NOTIFYICONDATAW),
            ]
            shell32.Shell_NotifyIconW.restype = wintypes.BOOL

            kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
            kernel32.GetModuleHandleW.restype = wintypes.HMODULE
            kernel32.GetCurrentThreadId.argtypes = []
            kernel32.GetCurrentThreadId.restype = wintypes.DWORD

            _WIN32_API = _Win32API(user32=user32, shell32=shell32, kernel32=kernel32)
            return _WIN32_API

    def _win32_error_message(action: str, code: int) -> str:
        """Build a user-displayable message while preserving the Win32 error."""
        if code:
            unsigned = code & 0xFFFFFFFF
            format_code = unsigned if unsigned < 0x80000000 else unsigned - 0x100000000
            code_text = f"0x{unsigned:08X}" if unsigned >= 0x80000000 else str(unsigned)
            try:
                detail = ctypes.FormatError(format_code).strip()
            except (OSError, ValueError):
                detail = ""
            if detail:
                return f"{action} failed (Windows error {code_text}: {detail})."
            return f"{action} failed (Windows error {code_text})."
        return f"{action} failed (Windows error unavailable)."

    def _hotkey_error_message(label: str, code: int) -> str:
        if code == ERROR_HOTKEY_ALREADY_REGISTERED:
            return (
                f"Could not register global hotkey {label}: already in use by another "
                f"application (Windows error {code})."
            )
        return _win32_error_message(f"Could not register global hotkey {label}", code)

    _class_counter = itertools.count(1)


class NativeShell:
    """Background Windows tray icon, show shortcut, and push-to-talk shortcut.

    Args:
        callback: Called with show/stop/quit/talk.start/talk.end on the shell
            thread. It should enqueue events rather than touch Tk.
        talk_hotkey: Press/release shortcut; defaults to Ctrl+Alt+V. Releasing
            its main key or any required modifier group ends the talk action.
        hotkey: Optional hotkey string or :class:`Hotkey`. Defaults to
            ``Ctrl+Alt+Space``.

    ``start()`` returns ``True`` only when the tray icon, both shortcuts, and
    the release-tracking timer were registered. Registration failures are recorded in the displayable
    :attr:`status` and :attr:`error` attributes and return ``False`` without
    raising into the application. ``stop()`` posts ``WM_QUIT`` to the shell
    thread, joins it, and removes the tray icon, hotkey, window, and class.
    """

    def __init__(
        self,
        callback: Callable[[str], None],
        *,
        hotkey: str | Hotkey = DEFAULT_HOTKEY,
        talk_hotkey: str | Hotkey = DEFAULT_TALK_HOTKEY,
    ) -> None:
        if not callable(callback):
            raise TypeError("callback must be callable")
        self._callback = callback
        self.hotkey = parse_hotkey(hotkey)
        self.talk_hotkey = parse_hotkey(talk_hotkey)
        if (self.hotkey.modifiers & ~MOD_NOREPEAT, self.hotkey.vk) == (
            self.talk_hotkey.modifiers & ~MOD_NOREPEAT, self.talk_hotkey.vk
        ):
            raise ValueError("talk_hotkey must differ from the show hotkey")

        self._lock = threading.RLock()
        self._lifecycle_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._stop_requested = threading.Event()
        self._thread_id: int | None = None
        self._api = None

        self._hwnd: int | None = None
        self._hinstance = None
        self._class_name: str | None = None
        self._class_registered = False
        self._wndproc = None
        self._nid = None
        self._tray_added = False
        self._hotkey_registered = False
        self._talk_hotkey_registered = False
        self._talk_timer_registered = False
        self._talk_active = False

        self._status = "Stopped"
        self._error: str | None = None
        self._running = False

    @property
    def status(self) -> str:
        """Thread-safe, user-displayable lifecycle or error status."""
        with self._lock:
            return self._status

    @property
    def error(self) -> str | None:
        """Last displayable error, or ``None`` when no error is active."""
        with self._lock:
            return self._error

    @property
    def running(self) -> bool:
        """Whether the background message loop is currently alive."""
        with self._lock:
            return bool(
                self._running
                and self._thread is not None
                and self._thread.is_alive()
                and self._error is None
            )

    @property
    def hotkey_registered(self) -> bool:
        """Whether RegisterHotKey currently owns the configured shortcut."""
        with self._lock:
            return self._hotkey_registered

    @property
    def talk_hotkey_registered(self) -> bool:
        """Whether RegisterHotKey owns the configured push-to-talk shortcut."""
        with self._lock:
            return self._talk_hotkey_registered

    @property
    def available(self) -> bool:
        """Whether a live tray icon can restore the hidden application window."""
        with self._lock:
            thread = self._thread
            return bool(
                self._tray_added
                and self._running
                and thread is not None
                and thread.is_alive()
            )

    def _set_error(self, message: str) -> None:
        with self._lock:
            self._error = message
            self._status = message

    def start(self, timeout: float = 5.0) -> bool:
        """Start the hidden window, tray icon, and global hotkey.

        Returns ``True`` on success or when already running. Returns ``False``
        on unsupported platforms, registration failure, or timeout; inspect
        :attr:`status` / :attr:`error` for a displayable reason.
        """
        if sys.platform != "win32":
            self._set_error("Windows tray shell is only available on Windows.")
            return False

        existing: threading.Thread | None = None
        with self._lifecycle_lock:
            candidate: threading.Thread | None = None
            with self._lock:
                candidate = self._thread
                if candidate is not None and candidate.is_alive():
                    if self._running or self._status == "Starting":
                        existing = candidate
            if existing is None and candidate is not None and candidate.is_alive():
                # A failed/stopped thread may still be unwinding after setting
                # _ready in its finally block.
                candidate.join(1.0)
                if candidate.is_alive():
                    self._set_error("Previous Windows tray shell thread is still stopping.")
                    return False

            if existing is None:
                with self._lock:
                    self._thread = None
                    self._api = None
                    self._thread_id = None
                    self._hwnd = None
                    self._hinstance = None
                    self._class_name = None
                    self._class_registered = False
                    self._wndproc = None
                    self._nid = None
                    self._tray_added = False
                    self._hotkey_registered = False
                    self._talk_hotkey_registered = False
                    self._talk_timer_registered = False
                    self._talk_active = False
                    self._error = None
                    self._status = "Starting"
                    self._running = False
                    self._ready.clear()
                    self._stop_requested.clear()
                    thread = threading.Thread(
                        target=self._thread_main,
                        name="freefall-windows-shell",
                        daemon=True,
                    )
                    self._thread = thread
            if existing is None:
                thread.start()

        target = existing if existing is not None else thread
        if not self._ready.wait(timeout):
            self._set_error("Timed out starting the Windows tray shell.")
            self.stop(timeout=timeout)
            return False

        with self._lock:
            return bool(
                self._running
                and self._error is None
                and target.is_alive()
            )

    def stop(self, timeout: float = 5.0) -> None:
        """Post ``WM_QUIT``, clean up Win32 resources, and join the thread."""
        with self._lifecycle_lock:
            with self._lock:
                thread = self._thread
                self._stop_requested.set()
            if thread is None:
                return

            if thread is threading.current_thread():
                # Called from inside the callback: request exit without self-join.
                self._post_quit()
                return

            if thread.is_alive():
                ready = self._ready
                if not ready.wait(timeout):
                    self._set_error(
                        "Timed out waiting for the Windows tray shell to initialize."
                    )
                    return
                self._post_quit()
                thread.join(timeout)
                if thread.is_alive():
                    self._set_error(
                        f"Windows tray shell thread did not stop within {timeout:g} seconds."
                    )
                    return

            with self._lock:
                if self._thread is thread:
                    self._thread = None
                    self._api = None

    def _post_quit(self) -> None:
        with self._lock:
            thread_id = self._thread_id
            api = self._api
            thread = self._thread
        if api is None or not thread_id:
            return
        ctypes.set_last_error(0)
        if not api.user32.PostThreadMessageW(thread_id, WM_QUIT, 0, 0):
            code = ctypes.get_last_error()
            # The message loop may have already exited between the checks.
            if thread is not None and thread.is_alive():
                self._set_error(_win32_error_message("PostThreadMessageW(WM_QUIT)", code))

    def _thread_main(self) -> None:
        api = None
        try:
            api = _load_win32_api()
            with self._lock:
                self._api = api
                self._thread_id = int(api.kernel32.GetCurrentThreadId())

            if not self._initialize(api):
                return

            with self._lock:
                if self._stop_requested.is_set():
                    return
                self._error = None
                self._status = (
                    f"Running: tray icon active; {self.hotkey.label} and "
                    f"talk {self.talk_hotkey.label} registered."
                )
                self._running = True
            self._ready.set()

            msg = wintypes.MSG()
            while True:
                ctypes.set_last_error(0)
                result = api.user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if result == -1:
                    code = ctypes.get_last_error()
                    self._set_error(_win32_error_message("GetMessageW", code))
                    break
                if result == 0:
                    break
                api.user32.TranslateMessage(ctypes.byref(msg))
                api.user32.DispatchMessageW(ctypes.byref(msg))
        except OSError as exc:
            self._set_error(f"Windows tray shell failed: {exc}")
        except Exception as exc:
            # Surface unexpected initialization failures in status rather than
            # losing them when start() checks the background thread.
            self._set_error(f"Windows tray shell failed: {type(exc).__name__}: {exc}")
        finally:
            cleanup_errors = self._cleanup(api)
            with self._lock:
                self._running = False
                self._thread_id = None
                self._api = None
                if cleanup_errors:
                    detail = "Cleanup failed: " + "; ".join(cleanup_errors)
                    if self._error is None:
                        self._error = detail
                        self._status = detail
                    else:
                        self._status = f"{self._error} {detail}"
                elif self._error is None:
                    self._status = "Stopped"
                self._class_registered = False
            self._ready.set()

    def _initialize(self, api: _Win32API) -> bool:
        ctypes.set_last_error(0)
        hinstance = api.kernel32.GetModuleHandleW(None)
        if not hinstance:
            code = ctypes.get_last_error()
            self._set_error(_win32_error_message("GetModuleHandleW", code))
            return False
        with self._lock:
            self._hinstance = hinstance

        # IDI_APPLICATION is MAKEINTRESOURCEW(32512). The shared system icon
        # must not be destroyed with DestroyIcon.
        icon_resource = ctypes.cast(ctypes.c_void_p(IDI_APPLICATION), wintypes.LPCWSTR)
        ctypes.set_last_error(0)
        hicon = api.user32.LoadIconW(None, icon_resource)
        if not hicon:
            code = ctypes.get_last_error()
            self._set_error(_win32_error_message("LoadIconW(IDI_APPLICATION)", code))
            return False

        with self._lock:
            class_name = f"FreefallNativeShell_{os.getpid()}_{next(_class_counter)}"
            self._class_name = class_name
            self._wndproc = WNDPROC(self._window_proc)
            wndproc = self._wndproc
            hinstance = self._hinstance

        window_class = WNDCLASSEXW()
        window_class.cbSize = ctypes.sizeof(WNDCLASSEXW)
        window_class.style = 0
        window_class.lpfnWndProc = wndproc
        window_class.cbClsExtra = 0
        window_class.cbWndExtra = 0
        window_class.hInstance = hinstance
        window_class.hIcon = hicon
        window_class.hCursor = None
        window_class.hbrBackground = None
        window_class.lpszMenuName = None
        window_class.lpszClassName = class_name
        window_class.hIconSm = hicon

        ctypes.set_last_error(0)
        atom = api.user32.RegisterClassExW(ctypes.byref(window_class))
        if not atom:
            code = ctypes.get_last_error()
            self._set_error(_win32_error_message("RegisterClassExW", code))
            return False
        with self._lock:
            self._class_registered = True

        ctypes.set_last_error(0)
        hwnd = api.user32.CreateWindowExW(
            WS_EX_TOOLWINDOW,
            class_name,
            TRAY_WINDOW_TITLE,
            0,  # no WS_VISIBLE: hidden top-level message window
            0,
            0,
            0,
            0,
            None,
            None,
            hinstance,
            None,
        )
        if not hwnd:
            code = ctypes.get_last_error()
            self._set_error(_win32_error_message("CreateWindowExW", code))
            return False
        with self._lock:
            self._hwnd = int(hwnd)

        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = TRAY_ICON_ID
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = TRAY_CALLBACK_MESSAGE
        nid.hIcon = hicon
        nid.szTip = TRAY_WINDOW_TITLE

        ctypes.set_last_error(0)
        if not api.shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)):
            code = ctypes.get_last_error()
            self._set_error(_win32_error_message("Shell_NotifyIconW(NIM_ADD)", code))
            return False
        with self._lock:
            self._nid = nid
            self._tray_added = True

        ctypes.set_last_error(0)
        if not api.user32.RegisterHotKey(
            hwnd,
            HOTKEY_ID,
            self.hotkey.modifiers,
            self.hotkey.vk,
        ):
            code = ctypes.get_last_error()
            self._set_error(_hotkey_error_message(self.hotkey.label, code))
            return False
        with self._lock:
            self._hotkey_registered = True

        ctypes.set_last_error(0)
        if not api.user32.RegisterHotKey(
            hwnd, TALK_HOTKEY_ID, self.talk_hotkey.modifiers, self.talk_hotkey.vk
        ):
            code = ctypes.get_last_error()
            self._set_error(_hotkey_error_message(self.talk_hotkey.label, code))
            return False
        with self._lock:
            self._talk_hotkey_registered = True

        ctypes.set_last_error(0)
        if not api.user32.SetTimer(hwnd, TALK_TIMER_ID, TALK_POLL_MS, None):
            code = ctypes.get_last_error()
            self._set_error(_win32_error_message("SetTimer(push-to-talk release tracking)", code))
            return False
        with self._lock:
            self._talk_timer_registered = True
        return True

    def _cleanup(self, api) -> list[str]:
        """Remove all native resources, collecting every cleanup failure."""
        if api is None:
            return []

        with self._lock:
            hwnd = self._hwnd
            class_name = self._class_name
            class_registered = self._class_registered
            hinstance = self._hinstance
            tray_added = self._tray_added
            hotkey_registered = self._hotkey_registered
            talk_hotkey_registered = self._talk_hotkey_registered
            talk_timer_registered = self._talk_timer_registered
            nid = self._nid

        errors: list[str] = []
        with self._lock:
            talk_active = self._talk_active
            self._talk_active = False
        if talk_active:
            try:
                self._emit(EVENT_TALK_END)
            except Exception:
                pass

        if hwnd and talk_timer_registered:
            ctypes.set_last_error(0)
            if not api.user32.KillTimer(hwnd, TALK_TIMER_ID):
                code = ctypes.get_last_error()
                errors.append(_win32_error_message("KillTimer(push-to-talk)", code))

        if hwnd and tray_added and nid is not None:
            ctypes.set_last_error(0)
            if not api.shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid)):
                code = ctypes.get_last_error()
                errors.append(_win32_error_message("Shell_NotifyIconW(NIM_DELETE)", code))

        if hwnd and talk_hotkey_registered:
            ctypes.set_last_error(0)
            if not api.user32.UnregisterHotKey(hwnd, TALK_HOTKEY_ID):
                code = ctypes.get_last_error()
                errors.append(_win32_error_message("UnregisterHotKey(push-to-talk)", code))

        if hwnd and hotkey_registered:
            ctypes.set_last_error(0)
            if not api.user32.UnregisterHotKey(hwnd, HOTKEY_ID):
                code = ctypes.get_last_error()
                errors.append(_win32_error_message("UnregisterHotKey", code))

        if hwnd:
            ctypes.set_last_error(0)
            if not api.user32.DestroyWindow(hwnd):
                code = ctypes.get_last_error()
                errors.append(_win32_error_message("DestroyWindow", code))

        if class_registered and class_name and hinstance:
            ctypes.set_last_error(0)
            if not api.user32.UnregisterClassW(class_name, hinstance):
                code = ctypes.get_last_error()
                errors.append(_win32_error_message("UnregisterClassW", code))

        with self._lock:
            self._hwnd = None
            self._hinstance = None
            self._class_name = None
            self._class_registered = False
            self._wndproc = None
            self._nid = None
            self._tray_added = False
            self._hotkey_registered = False
            self._talk_hotkey_registered = False
            self._talk_timer_registered = False
            self._talk_active = False
        return errors

    def _emit(self, event: str) -> None:
        if event not in EVENTS:
            raise ValueError(f"unsupported shell event: {event!r}")
        self._callback(event)

    def _window_proc(self, hwnd, message, wparam, lparam):
        api = self._api
        if api is None:
            return 0

        message = int(message)
        if message == WM_HOTKEY:
            identifier = int(wparam)
            if identifier == HOTKEY_ID:
                self._emit(EVENT_SHOW)
            elif identifier == TALK_HOTKEY_ID:
                with self._lock:
                    start_talk = not self._talk_active and self._talk_hotkey_registered
                    if start_talk:
                        self._talk_active = True
                if start_talk:
                    self._emit(EVENT_TALK_START)
            return 0

        if message == WM_TIMER and int(wparam) == TALK_TIMER_ID:
            with self._lock:
                active = self._talk_active
            if active and not self._talk_chord_held(api):
                with self._lock:
                    end_talk = self._talk_active
                    self._talk_active = False
                if end_talk:
                    self._emit(EVENT_TALK_END)
            return 0

        if message == TRAY_CALLBACK_MESSAGE:
            if int(wparam) != TRAY_ICON_ID:
                return 0
            action = tray_message_action(int(lparam) & 0xFFFF)
            if action == "show":
                self._emit(EVENT_SHOW)
            elif action == "menu":
                try:
                    selected = self._show_tray_menu(api, hwnd)
                except OSError as exc:
                    self._set_error(f"Could not open Freefall tray menu: {exc}")
                else:
                    if selected is not None:
                        self._emit(selected)
            return 0

        return api.user32.DefWindowProcW(hwnd, message, wparam, lparam)

    def _talk_chord_held(self, api) -> bool:
        """Poll each side-specific modifier so releasing any chord key ends PTT."""
        down = api.user32.GetAsyncKeyState
        if not int(down(self.talk_hotkey.vk)) & 0x8000:
            return False
        modifier_keys = {
            MOD_CONTROL: (VK_LCONTROL, VK_RCONTROL),
            MOD_ALT: (VK_LMENU, VK_RMENU),
            MOD_SHIFT: (VK_LSHIFT, VK_RSHIFT),
            MOD_WIN: (VK_LWIN, VK_RWIN),
        }
        for modifier, keys in modifier_keys.items():
            if self.talk_hotkey.modifiers & modifier and not any(
                int(down(key)) & 0x8000 for key in keys
            ):
                return False
        return True

    def _show_tray_menu(self, api: _Win32API, hwnd) -> str | None:
        ctypes.set_last_error(0)
        menu = api.user32.CreatePopupMenu()
        if not menu:
            code = ctypes.get_last_error()
            raise OSError(_win32_error_message("CreatePopupMenu", code))

        failed = False
        try:
            for command_id, label in MENU_ITEMS:
                ctypes.set_last_error(0)
                if not api.user32.AppendMenuW(menu, MF_STRING, command_id, label):
                    code = ctypes.get_last_error()
                    raise OSError(_win32_error_message(f"AppendMenuW({label!r})", code))

            point = wintypes.POINT()
            ctypes.set_last_error(0)
            if not api.user32.GetCursorPos(ctypes.byref(point)):
                code = ctypes.get_last_error()
                raise OSError(_win32_error_message("GetCursorPos", code))

            # Standard tray-menu activation sequence. This is best-effort
            # because Windows may deny foreground activation; the menu still
            # works via TrackPopupMenu.
            api.user32.SetForegroundWindow(hwnd)

            ctypes.set_last_error(0)
            command = api.user32.TrackPopupMenu(
                menu,
                TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY,
                point.x,
                point.y,
                0,
                hwnd,
                None,
            )
            # With TPM_RETURNCMD, zero means the user dismissed the menu.
            selected = None if not command else menu_command_event(int(command))

            ctypes.set_last_error(0)
            if not api.user32.PostMessageW(hwnd, WM_NULL, 0, 0):
                code = ctypes.get_last_error()
                raise OSError(_win32_error_message("PostMessageW(WM_NULL)", code))
            return selected
        except BaseException:
            failed = True
            raise
        finally:
            ctypes.set_last_error(0)
            if not api.user32.DestroyMenu(menu) and not failed:
                code = ctypes.get_last_error()
                raise OSError(_win32_error_message("DestroyMenu", code))
