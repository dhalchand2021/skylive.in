"""Windows process/window binding and UI Automation for Freefall.

This module is the Windows counterpart of the macOS accessibility helpers
used by the protocol session. It deliberately works through UI Automation
patterns only: it never moves the pointer, never calls ``SendInput`` and
never falls back to foreground keyboard or mouse injection.

Public API
----------
``Target(pid, start_time, name)`` binds a live process instance. ``start_time``
is the Win32 process creation FILETIME, so a reused PID never matches.

``list_targets`` and ``resolve_target`` feed the user's app picker.
``validate_target``, ``target_windows`` and ``frontmost_target`` report only
the bound process instance.

``Accessibility.elements`` walks the target's UIA tree with strict bounds
(4000 nodes / depth 64), drops password fields together with their subtrees
before reading any name or value, drops every foreign PID, maps physical
screen rectangles into the requested frame, and returns protocol
``AXElement`` dictionaries.

``Accessibility.act`` re-reads the live tree and checks RuntimeId, role,
name/identifier and bounds before invoking a UIA pattern. ``background``
performs non-activating click/type/scroll actions for the Windows protocol
session and returns an error when it cannot guarantee that foreground focus
is left untouched.

Result dictionaries use ``{"ok": True, "via": "<via>"}`` or
``{"ok": False, "error": "<code or detail>"}``.
"""
from __future__ import annotations

import ctypes
import inspect
import math
import ntpath
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Iterator

__all__ = [
    "Accessibility",
    "MAX_DEPTH",
    "MAX_ELEMENTS",
    "MAX_NODES",
    "Target",
    "frontmost_target",
    "list_targets",
    "resolve_target",
    "target_windows",
    "validate_target",
]

# Walk/table limits mirror the macOS and Rust clients.
MAX_NODES = 4000
MAX_DEPTH = 64
MAX_ELEMENTS = 150
MAX_VALUE_CHARS = 200
MAX_TYPE_CHARS = 2000
MAX_APPEND_TEXT = 100_000
MAX_CONTEXTS = 8
BOUNDS_TOLERANCE = 1

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_PROCESS_SYNCHRONIZE = 0x00100000
_WAIT_TIMEOUT = 0x00000102
_DWMWA_EXTENDED_FRAME_BOUNDS = 9
_DWMWA_CLOAKED = 14
_FRAME_HOST_CLASS = "ApplicationFrameWindow"
_CORE_WINDOW_CLASS = "Windows.UI.Core.CoreWindow"
_MAX_TITLE_CHARS = 4096
_MAX_PROCESS_PATH_CHARS = 32768

# UIA ControlType ids and their macOS-style protocol roles.
_ROLE_BY_CONTROL_TYPE: dict[int, str] = {
    50000: "AXButton",
    50002: "AXCheckBox",
    50003: "AXComboBox",
    50004: "AXTextField",
    50005: "AXLink",
    50006: "AXImage",
    50007: "AXRow",
    50008: "AXList",
    50009: "AXMenu",
    50010: "AXMenuBar",
    50011: "AXMenuItem",
    50012: "AXProgressIndicator",
    50013: "AXRadioButton",
    50014: "AXScrollBar",
    50015: "AXSlider",
    50016: "AXIncrementor",
    50017: "AXGroup",
    50018: "AXTabGroup",
    50019: "AXTab",
    50020: "AXStaticText",
    50021: "AXToolbar",
    50022: "AXHelpTag",
    50023: "AXOutline",
    50024: "AXRow",
    50025: "AXGroup",
    50026: "AXGroup",
    50027: "AXValueIndicator",
    50028: "AXTable",
    50029: "AXCell",
    50030: "AXTextArea",
    50031: "AXButton",
    50032: "AXWindow",
    50033: "AXGroup",
    50036: "AXTable",
    50040: "AXMenuBar",
}

_ACTIONABLE_ROLES = frozenset(
    {
        "AXButton",
        "AXCheckBox",
        "AXRadioButton",
        "AXMenuItem",
        "AXMenuButton",
        "AXPopUpButton",
        "AXLink",
        "AXDisclosureTriangle",
        "AXMenuBarItem",
        "AXTab",
        "AXTextField",
        "AXTextArea",
        "AXSearchField",
        "AXComboBox",
        "AXCell",
        "AXRow",
        "AXSlider",
        "AXIncrementor",
    }
)
_CONTENT_ROLES = frozenset({"AXStaticText", "AXImage"})
_OUTPUT_ROLES = _ACTIONABLE_ROLES | _CONTENT_ROLES
_TEXT_ROLES = frozenset(
    {"AXTextField", "AXTextArea", "AXSearchField", "AXComboBox"}
)
_FOCUSABLE_TEXT_ROLES = frozenset(
    {"AXTextField", "AXTextArea", "AXSearchField", "AXComboBox"}
)
_VALUE_ROLES = _TEXT_ROLES | frozenset(
    {"AXStaticText", "AXSlider", "AXIncrementor"}
)

_PATTERN_IDS: dict[str, int] = {
    "invoke": 10000,
    "selection": 10010,
    "toggle": 10015,
    "value": 10002,
    "scroll": 10004,
    "expand": 10005,
    "text": 10014,
    "legacy": 10018,
}
_PATTERN_GETTERS: dict[str, str] = {
    "invoke": "GetInvokePattern",
    "selection": "GetSelectionItemPattern",
    "toggle": "GetTogglePattern",
    "value": "GetValuePattern",
    "scroll": "GetScrollPattern",
    "expand": "GetExpandCollapsePattern",
    "text": "GetTextPattern",
    "legacy": "GetLegacyIAccessiblePattern",
}
_TOO_LARGE = object()


@dataclass
class Target:
    """A live process instance: PID plus its creation time."""

    pid: int
    start_time: int
    name: str


@dataclass
class _Candidate:
    control: Any
    role: str
    title: str
    ident: str
    enabled: bool
    screen_rect: tuple[int, int, int, int] | None
    depth: int
    order: int
    focused: bool = False


@dataclass
class _CachedElement:
    n: int
    signature: tuple[str, str, str, int, int, int, int]
    runtime_id: tuple[int, ...]
    screen_rect: tuple[int, int, int, int]
    region: tuple[float, float, float, float]
    size: tuple[float, float]


@dataclass
class _ElementContext:
    target_key: tuple[int, int]
    region: tuple[float, float, float, float]
    size: tuple[float, float]
    by_n: dict[int, _CachedElement]
    by_signature: dict[tuple[str, str, str, int, int, int, int], _CachedElement]


# --------------------------------------------------------------------- Win32


class _FILETIME(ctypes.Structure):
    _fields_ = [
        ("dwLowDateTime", ctypes.c_uint32),
        ("dwHighDateTime", ctypes.c_uint32),
    ]


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_int32),
        ("top", ctypes.c_int32),
        ("right", ctypes.c_int32),
        ("bottom", ctypes.c_int32),
    ]


_ENUM_PROC = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)(
    ctypes.c_int,
    ctypes.c_void_p,
    ctypes.c_void_p,
)


class _Win32API:
    """Thin ctypes adapter with explicit pointer-sized Win64 signatures."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise OSError("Win32 is only available on Windows")
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        try:
            self._dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
        except OSError:
            self._dwmapi = None

        user32 = self._user32
        user32.EnumWindows.argtypes = [_ENUM_PROC, ctypes.c_void_p]
        user32.EnumWindows.restype = ctypes.c_int
        user32.EnumChildWindows.argtypes = [
            ctypes.c_void_p,
            _ENUM_PROC,
            ctypes.c_void_p,
        ]
        user32.EnumChildWindows.restype = ctypes.c_int
        user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
        user32.IsWindowVisible.restype = ctypes.c_int
        user32.IsIconic.argtypes = [ctypes.c_void_p]
        user32.IsIconic.restype = ctypes.c_int
        user32.GetWindowThreadProcessId.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        user32.GetWindowThreadProcessId.restype = ctypes.c_uint32
        user32.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_wchar_p,
            ctypes.c_int,
        ]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetClassNameW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_wchar_p,
            ctypes.c_int,
        ]
        user32.GetClassNameW.restype = ctypes.c_int
        user32.GetWindowRect.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(_RECT),
        ]
        user32.GetWindowRect.restype = ctypes.c_int
        user32.GetForegroundWindow.argtypes = []
        user32.GetForegroundWindow.restype = ctypes.c_void_p

        kernel32 = self._kernel32
        kernel32.OpenProcess.argtypes = [
            ctypes.c_uint32,
            ctypes.c_int,
            ctypes.c_uint32,
        ]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int
        kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel32.WaitForSingleObject.restype = ctypes.c_uint32
        kernel32.GetProcessTimes.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(_FILETIME),
            ctypes.POINTER(_FILETIME),
            ctypes.POINTER(_FILETIME),
            ctypes.POINTER(_FILETIME),
        ]
        kernel32.GetProcessTimes.restype = ctypes.c_int
        kernel32.QueryFullProcessImageNameW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_wchar_p,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        kernel32.QueryFullProcessImageNameW.restype = ctypes.c_int

        if self._dwmapi is not None:
            self._dwmapi.DwmGetWindowAttribute.argtypes = [
                ctypes.c_void_p,
                ctypes.c_uint32,
                ctypes.c_void_p,
                ctypes.c_uint32,
            ]
            self._dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long

    def enum_top_windows(self) -> list[int]:
        handles: list[int] = []

        @_ENUM_PROC
        def collect(hwnd: Any, _lparam: Any) -> int:
            handles.append(int(hwnd or 0))
            return 1

        self._user32.EnumWindows(collect, 0)
        return [hwnd for hwnd in handles if hwnd]

    def enum_child_windows(self, hwnd: int) -> list[int]:
        handles: list[int] = []

        @_ENUM_PROC
        def collect(child: Any, _lparam: Any) -> int:
            handles.append(int(child or 0))
            return 1

        self._user32.EnumChildWindows(int(hwnd), collect, 0)
        return [child for child in handles if child]

    def is_window_visible(self, hwnd: int) -> bool:
        return bool(self._user32.IsWindowVisible(int(hwnd)))

    def is_iconic(self, hwnd: int) -> bool:
        return bool(self._user32.IsIconic(int(hwnd)))

    def is_cloaked(self, hwnd: int) -> bool:
        if self._dwmapi is None:
            return False
        cloaked = ctypes.c_uint32(0)
        result = self._dwmapi.DwmGetWindowAttribute(
            int(hwnd),
            _DWMWA_CLOAKED,
            ctypes.byref(cloaked),
            ctypes.sizeof(cloaked),
        )
        return result == 0 and cloaked.value != 0

    def window_pid(self, hwnd: int) -> int:
        pid = ctypes.c_uint32(0)
        self._user32.GetWindowThreadProcessId(int(hwnd), ctypes.byref(pid))
        return int(pid.value)

    def window_class(self, hwnd: int) -> str:
        buffer = ctypes.create_unicode_buffer(256)
        length = self._user32.GetClassNameW(int(hwnd), buffer, len(buffer))
        return buffer.value[: max(0, int(length))]

    def window_text(self, hwnd: int) -> str:
        length = int(self._user32.GetWindowTextLengthW(int(hwnd)))
        if length <= 0:
            return ""
        size = min(length + 1, _MAX_TITLE_CHARS)
        buffer = ctypes.create_unicode_buffer(size)
        self._user32.GetWindowTextW(int(hwnd), buffer, size)
        return buffer.value

    def window_rect(self, hwnd: int) -> tuple[int, int, int, int] | None:
        rect = _RECT()
        if self._dwmapi is not None:
            result = self._dwmapi.DwmGetWindowAttribute(
                int(hwnd),
                _DWMWA_EXTENDED_FRAME_BOUNDS,
                ctypes.byref(rect),
                ctypes.sizeof(rect),
            )
            if result == 0 and rect.right > rect.left and rect.bottom > rect.top:
                return rect.left, rect.top, rect.right, rect.bottom
        rect = _RECT()
        if not self._user32.GetWindowRect(int(hwnd), ctypes.byref(rect)):
            return None
        return int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)

    def foreground_hwnd(self) -> int:
        return int(self._user32.GetForegroundWindow() or 0)

    def _open_live_process(self, pid: int) -> int | None:
        if type(pid) is not int or not 0 < pid <= 0xFFFFFFFF:
            return None
        handle = self._kernel32.OpenProcess(
            _PROCESS_QUERY_LIMITED_INFORMATION | _PROCESS_SYNCHRONIZE,
            0,
            pid,
        )
        if not handle:
            return None
        # A process object outlives its process while a handle is open.
        if self._kernel32.WaitForSingleObject(handle, 0) != _WAIT_TIMEOUT:
            self._kernel32.CloseHandle(handle)
            return None
        return int(handle)

    def process_start_time(self, pid: int) -> int | None:
        handle = self._open_live_process(pid)
        if not handle:
            return None
        try:
            creation = _FILETIME()
            exit_time = _FILETIME()
            kernel_time = _FILETIME()
            user_time = _FILETIME()
            ok = self._kernel32.GetProcessTimes(
                handle,
                ctypes.byref(creation),
                ctypes.byref(exit_time),
                ctypes.byref(kernel_time),
                ctypes.byref(user_time),
            )
            if not ok:
                return None
            value = (int(creation.dwHighDateTime) << 32) | int(
                creation.dwLowDateTime
            )
            return value or None
        finally:
            self._kernel32.CloseHandle(handle)

    def process_image_path(self, pid: int) -> str | None:
        handle = self._open_live_process(pid)
        if not handle:
            return None
        try:
            buffer = ctypes.create_unicode_buffer(_MAX_PROCESS_PATH_CHARS)
            size = ctypes.c_uint32(len(buffer))
            ok = self._kernel32.QueryFullProcessImageNameW(
                handle,
                0,
                buffer,
                ctypes.byref(size),
            )
            if not ok:
                return None
            return buffer.value[: int(size.value)] or None
        finally:
            self._kernel32.CloseHandle(handle)


_WIN32_LOCK = threading.Lock()
_WIN32_API: Any | None = None
_DPI_CHECKED = False


def _win32_api() -> Any | None:
    global _WIN32_API
    if _WIN32_API is not None:
        return _WIN32_API
    if sys.platform != "win32":
        return None
    with _WIN32_LOCK:
        if _WIN32_API is None:
            try:
                _WIN32_API = _Win32API()
            except OSError:
                return None
    return _WIN32_API


def _ensure_dpi_aware() -> None:
    global _DPI_CHECKED
    if _DPI_CHECKED or sys.platform != "win32":
        return
    _DPI_CHECKED = True
    try:
        from ._win32 import ensure_dpi_aware

        ensure_dpi_aware()
    except Exception:
        # Coordinates remain usable when awareness was already set by a host.
        pass


# --------------------------------------------------------- targets / windows


def _target_parts(target: Any) -> tuple[int, int] | None:
    try:
        pid = target.pid
        start_time = target.start_time
    except Exception:
        return None
    if (
        type(pid) is not int
        or type(start_time) is not int
        or not 0 < pid <= 0xFFFFFFFF
        or start_time <= 0
    ):
        return None
    return pid, start_time


def _target_key(target: Any) -> tuple[int, int] | None:
    return _target_parts(target)


def _safe_call(fn: Any, *args: Any, default: Any = None) -> Any:
    if not callable(fn):
        return default
    try:
        return fn(*args)
    except Exception:
        return default


def _window_owner(api: Any, hwnd: int) -> tuple[int, int]:
    """Return (owning PID, UIA root HWND), attributing UWP CoreWindows."""

    pid = _safe_call(api.window_pid, hwnd, default=0)
    if type(pid) is not int or pid <= 0:
        return 0, hwnd
    cls = _safe_call(api.window_class, hwnd, default="")
    if cls == _FRAME_HOST_CLASS:
        children = _safe_call(api.enum_child_windows, hwnd, default=[])
        for child in children or ():
            child_pid = _safe_call(api.window_pid, child, default=0)
            if (
                type(child_pid) is int
                and child_pid > 0
                and child_pid != pid
                and _safe_call(api.window_class, child, default="")
                == _CORE_WINDOW_CLASS
            ):
                return child_pid, int(child)
    return pid, int(hwnd)


def _process_display_name(api: Any, pid: int, fallback: str = "") -> str:
    path = _safe_call(api.process_image_path, pid, default=None)
    if isinstance(path, str) and path:
        name = ntpath.basename(path.replace("/", "\\"))
        if name:
            return name
    title = _clean_text(fallback)
    return title or f"pid {pid}"


def _enumerate_user_targets(api: Any) -> list[tuple[Target, str]]:
    handles = _safe_call(api.enum_top_windows, default=[]) or []
    pid_info: dict[int, tuple[int, str] | None] = {}
    seen: set[tuple[int, int]] = set()
    result: list[tuple[Target, str]] = []

    for hwnd in handles:
        visible = _safe_call(api.is_window_visible, hwnd, default=False)
        cloaked = _safe_call(api.is_cloaked, hwnd, default=False)
        if not visible or cloaked:
            continue
        title = _clean_text(_safe_call(api.window_text, hwnd, default=""))
        if not title:
            continue
        pid, _root = _window_owner(api, hwnd)
        if pid <= 0:
            continue
        if pid not in pid_info:
            start = _safe_call(api.process_start_time, pid, default=None)
            if type(start) is not int or start <= 0:
                pid_info[pid] = None
            else:
                pid_info[pid] = (
                    start,
                    _process_display_name(api, pid, title),
                )
        info = pid_info[pid]
        if info is None:
            continue
        start, name = info
        key = (pid, start)
        if key in seen:
            continue
        seen.add(key)
        result.append((Target(pid=pid, start_time=start, name=name), title))
    return result


def list_targets() -> list[Target]:
    """Return visible, selectable process instances in front-to-back order."""

    api = _win32_api()
    if api is None:
        return []
    _ensure_dpi_aware()
    try:
        return [target for target, _title in _enumerate_user_targets(api)]
    except Exception:
        return []


def resolve_target(query: str | int) -> Target:
    """Resolve a PID, executable name/stem, or window title to one instance."""

    if isinstance(query, bool) or not isinstance(query, (str, int)):
        raise LookupError("target query must be a process name, window title, or PID")
    api = _win32_api()
    if api is None:
        raise LookupError("Windows target discovery is unavailable")
    _ensure_dpi_aware()
    items = _enumerate_user_targets(api)

    numeric_pid: int | None = None
    if isinstance(query, int):
        numeric_pid = query
    else:
        text = query.strip()
        if not text:
            raise LookupError("target query is empty")
        if text.isdecimal():
            numeric_pid = int(text)

    if numeric_pid is not None:
        for target, _title in items:
            if target.pid == numeric_pid:
                return target
        raise LookupError(f"target PID is not running with a visible window: {query}")

    text = query.strip()
    folded = text.casefold()
    basename = ntpath.basename(text.replace("/", "\\")).casefold()

    def name_matches(target: Target) -> bool:
        name = target.name.casefold()
        stem = name[:-4] if name.endswith(".exe") else name
        return (
            folded in {name, stem}
            or basename in {name, stem}
        )

    for target, _title in items:
        if name_matches(target):
            return target
    for target, title in items:
        if title.casefold() == folded:
            return target
    for target, title in items:
        if folded in title.casefold():
            return target
    for target, _title in items:
        if folded in target.name.casefold():
            return target
    raise LookupError(f"target not found: {query!r}")


def validate_target(target: Target) -> bool:
    """Return True only when PID and process creation time still match."""

    return _validate_target_with_api(target, _win32_api())


def _validate_target_with_api(target: Target, api: Any | None) -> bool:
    parts = _target_parts(target)
    if parts is None or api is None:
        return False
    pid, expected_start = parts
    actual = _safe_call(api.process_start_time, pid, default=None)
    return type(actual) is int and actual == expected_start and actual > 0


def _target_window_records(
    target: Target,
    api: Any | None = None,
) -> list[dict[str, Any]]:
    if api is None:
        api = _win32_api()
    if api is None or not _validate_target_with_api(target, api):
        return []
    _ensure_dpi_aware()
    handles = _safe_call(api.enum_top_windows, default=[]) or []
    out: list[dict[str, Any]] = []

    for hwnd in handles:
        owner_pid, ax_root = _window_owner(api, hwnd)
        if owner_pid != target.pid:
            continue
        if (
            not _safe_call(api.is_window_visible, hwnd, default=False)
            or _safe_call(api.is_iconic, hwnd, default=False)
            or _safe_call(api.is_cloaked, hwnd, default=False)
        ):
            continue
        rect = _safe_call(api.window_rect, hwnd, default=None)
        if not rect or len(rect) != 4:
            continue
        left, top, right, bottom = (int(v) for v in rect)
        width, height = right - left, bottom - top
        if width <= 0 or height <= 0:
            continue
        title = _clean_text(_safe_call(api.window_text, hwnd, default=""))
        out.append(
            {
                "hwnd": int(hwnd),
                "ax_root": int(ax_root),
                "pid": int(target.pid),
                "title": title,
                "x": left,
                "y": top,
                "w": width,
                "h": height,
            }
        )

    if not _validate_target_with_api(target, api):
        return []
    return out


def target_windows(target: Target) -> list[dict[str, Any]]:
    """Return the target's visible, uncloaked, non-minimized top-level windows."""

    records = _target_window_records(target)
    return [
        {
            "hwnd": record["hwnd"],
            "pid": record["pid"],
            "title": record["title"],
            "x": record["x"],
            "y": record["y"],
            "w": record["w"],
            "h": record["h"],
        }
        for record in records
    ]


def frontmost_target() -> Target | None:
    """Return the process instance owning the foreground window, if any."""

    api = _win32_api()
    if api is None:
        return None
    _ensure_dpi_aware()
    try:
        hwnd = _safe_call(api.foreground_hwnd, default=0)
        if not hwnd or not api.is_window_visible(hwnd) or api.is_cloaked(hwnd):
            return None
        pid, _root = _window_owner(api, hwnd)
        if pid <= 0:
            return None
        start = api.process_start_time(pid)
        if type(start) is not int or start <= 0:
            return None
        title = _clean_text(api.window_text(hwnd))
        return Target(pid=pid, start_time=start, name=_process_display_name(api, pid, title))
    except Exception:
        return None


def owns_point(target: Target, x: float, y: float) -> bool:
    """Check the visible window under a Drive point against the bound PID."""
    if sys.platform != "win32" or not validate_target(target):
        return False
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.WindowFromPoint.argtypes = [wintypes.POINT]
    user32.WindowFromPoint.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    hwnd = user32.WindowFromPoint(wintypes.POINT(round(x), round(y)))
    pid = wintypes.DWORD()
    if not hwnd or not user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)):
        return False
    return pid.value == target.pid and validate_target(target)


# ------------------------------------------------------- geometry / text


def _clean_text(value: Any, limit: int = MAX_VALUE_CHARS) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        try:
            value = str(value)
        except Exception:
            return ""
    normalized = " ".join(
        "".join(ch if ch.isprintable() else " " for ch in value).split()
    )
    return normalized[:limit]


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if type(value) is int:
        return value
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return int(value)
    return None


def _round_away(value: float) -> int:
    if value >= 0:
        return int(math.floor(value + 0.5))
    return int(math.ceil(value - 0.5))


def _normalize_region_size(
    region: Any,
    size: Any,
) -> tuple[
    tuple[float, float, float, float],
    tuple[float, float],
] | None:
    if not isinstance(region, (list, tuple)) or len(region) != 4:
        return None
    if not isinstance(size, (list, tuple)) or len(size) != 2:
        return None
    numbers: list[float] = []
    for value in (*region, *size):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        if not math.isfinite(number):
            return None
        numbers.append(number)
    rx, ry, rw, rh, fw, fh = numbers
    if rw <= 0 or rh <= 0 or fw <= 0 or fh <= 0:
        return None
    return (rx, ry, rw, rh), (fw, fh)


def _uia_rect(rect: Any) -> tuple[int, int, int, int] | None:
    if rect is None:
        return None
    try:
        left = getattr(rect, "left", None)
        top = getattr(rect, "top", None)
        right = getattr(rect, "right", None)
        bottom = getattr(rect, "bottom", None)
        if None not in (left, top, right, bottom):
            l = _round_away(float(left))
            t = _round_away(float(top))
            r = _round_away(float(right))
            b = _round_away(float(bottom))
            return l, t, r - l, b - t
        if all(hasattr(rect, attr) for attr in ("x", "y", "width", "height")):
            x = _round_away(float(rect.x))
            y = _round_away(float(rect.y))
            return x, y, _round_away(float(rect.width)), _round_away(float(rect.height))
        values = list(rect)
        if len(values) == 4:
            l, t, r, b = (_round_away(float(v)) for v in values)
            return l, t, r - l, b - t
    except Exception:
        return None
    return None


def _to_frame(
    screen_rect: tuple[int, int, int, int],
    region: tuple[float, float, float, float],
    size: tuple[float, float],
) -> tuple[int, int, int, int]:
    left, top, width, height = screen_rect
    rx, ry, rw, rh = region
    fw, fh = size
    sx, sy = fw / rw, fh / rh
    return (
        _round_away((left - rx) * sx),
        _round_away((top - ry) * sy),
        _round_away(width * sx),
        _round_away(height * sy),
    )


def _frame_to_screen(
    px: int,
    py: int,
    region: tuple[float, float, float, float],
    size: tuple[float, float],
) -> tuple[float, float]:
    rx, ry, rw, rh = region
    fw, fh = size
    return (
        rx + (px + 0.5) * rw / fw,
        ry + (py + 0.5) * rh / fh,
    )


def _rects_near(
    first: tuple[int, int, int, int] | tuple[int, ...],
    second: tuple[int, int, int, int] | tuple[int, ...],
    tolerance: int = BOUNDS_TOLERANCE,
) -> bool:
    if len(first) != 4 or len(second) != 4:
        return False
    return all(abs(int(a) - int(b)) <= tolerance for a, b in zip(first, second))


def _rect_contains(
    rect: tuple[int, int, int, int] | None,
    x: float,
    y: float,
) -> bool:
    if rect is None:
        return False
    left, top, width, height = rect
    return left <= x < left + width and top <= y < top + height


# ------------------------------------------------------------- UIA helpers


def _read_attr(obj: Any, name: str, default: Any = None) -> Any:
    try:
        return getattr(obj, name)
    except Exception:
        return default


def _read_optional(obj: Any, name: str) -> tuple[bool, Any]:
    try:
        return True, getattr(obj, name)
    except Exception:
        return False, None


def _runtime_id(control: Any) -> tuple[int, ...]:
    getter = _read_attr(control, "GetRuntimeId", None)
    if not callable(getter):
        return ()
    try:
        runtime_id = getter()
        if runtime_id is None:
            return ()
        return tuple(int(value) for value in runtime_id)
    except Exception:
        return ()


def _get_pattern(control: Any, name: str) -> Any | None:
    generic = _read_attr(control, "GetPattern", None)
    if callable(generic):
        try:
            pattern = generic(_PATTERN_IDS[name])
        except Exception:
            return None
        return pattern if pattern is not None else None
    getter = _read_attr(control, _PATTERN_GETTERS[name], None)
    if callable(getter):
        try:
            return getter()
        except Exception:
            return None
    return None


def _call_with_wait(fn: Any, *args: Any) -> Any:
    try:
        signature = inspect.signature(fn)
    except (TypeError, ValueError):
        signature = None
    if signature is not None and "waitTime" in signature.parameters:
        return fn(*args, waitTime=0)
    return fn(*args)


def _pattern_success(result: Any) -> bool:
    # Real uiautomation wrappers return bool; accepting a side-effect-only
    # mock that returns None keeps the adapter easy to embed in callers.
    return result is not False and result != 0


def _pattern_call(pattern: Any, method: str, *args: Any) -> tuple[bool, bool]:
    fn = _read_attr(pattern, method, None)
    if not callable(fn):
        return False, False
    try:
        result = _call_with_wait(fn, *args)
    except Exception:
        return True, False
    return True, _pattern_success(result)


def _children(control: Any) -> Iterator[Any]:
    first_fn = _read_attr(control, "GetFirstChildControl", None)
    next_fn = _read_attr(control, "GetNextSiblingControl", None)
    if callable(first_fn):
        def walk_siblings() -> Iterator[Any]:
            child = _safe_call(first_fn, default=None)
            while child is not None:
                yield child
                child_next = _read_attr(child, "GetNextSiblingControl", None)
                if not callable(child_next):
                    child_next = next_fn
                child = _safe_call(child_next, default=None)
                if not callable(child_next):
                    break

        return walk_siblings()

    get_children = _read_attr(control, "GetChildren", None)
    if callable(get_children):
        def walk_list() -> Iterator[Any]:
            children = _safe_call(get_children, default=None)
            if children:
                yield from children

        return walk_list()
    return iter(())


def _walk_target(
    target: Target,
    roots: list[Any],
    *,
    read_focus: bool = False,
) -> list[_Candidate]:
    """Breadth-free DFS bounded to MAX_NODES and MAX_DEPTH."""

    candidates: list[_Candidate] = []
    stack: list[tuple[Iterator[Any], int]] = [(iter(roots), 0)]
    visited = 0
    order = 0

    while stack and visited < MAX_NODES:
        iterator, depth = stack[-1]
        try:
            control = next(iterator)
        except StopIteration:
            stack.pop()
            continue
        visited += 1

        pid = _read_attr(control, "ProcessId", None)
        if type(pid) is not int or pid != target.pid:
            continue

        # Privacy gate: nothing about a password field (or anything below it)
        # is read except ProcessId and IsPassword.
        is_password = _read_attr(control, "IsPassword", True)
        try:
            password = is_password is True or bool(is_password)
        except Exception:
            password = True
        if password:
            continue

        control_type = _read_attr(control, "ControlType", None)
        if type(control_type) is int:
            role = _ROLE_BY_CONTROL_TYPE.get(control_type, "AXGroup")
        else:
            role = "AXGroup"
        screen_rect = _uia_rect(_read_attr(control, "BoundingRectangle", None))

        title = ""
        ident = ""
        enabled = False
        focused = False
        if role in _OUTPUT_ROLES:
            title = _clean_text(_read_attr(control, "Name", ""), MAX_VALUE_CHARS)
            ident = _clean_text(
                _read_attr(control, "AutomationId", ""), MAX_VALUE_CHARS
            )
            enabled = bool(_read_attr(control, "IsEnabled", False))
            if read_focus and role in _FOCUSABLE_TEXT_ROLES:
                focused = bool(_read_attr(control, "HasKeyboardFocus", False))

        if screen_rect is not None and screen_rect[2] > 0 and screen_rect[3] > 0:
            candidates.append(
                _Candidate(
                    control=control,
                    role=role,
                    title=title,
                    ident=ident,
                    enabled=enabled,
                    screen_rect=screen_rect,
                    depth=depth,
                    order=order,
                    focused=focused,
                )
            )
            order += 1

        if depth < MAX_DEPTH:
            stack.append((_children(control), depth + 1))

    return candidates


def _textpattern_text(pattern: Any, max_chars: int) -> str | None:
    if pattern is None:
        return None
    try:
        document_range = pattern.DocumentRange
    except Exception:
        return None
    getter = _read_attr(document_range, "GetText", None)
    if not callable(getter):
        return None
    try:
        try:
            text = getter(max_chars)
        except TypeError:
            text = getter()
    except Exception:
        return None
    return text if isinstance(text, str) else None


def _read_value(control: Any, role: str) -> str:
    if role not in _VALUE_ROLES:
        return ""
    value_pattern = _get_pattern(control, "value")
    if value_pattern is not None:
        present, value = _read_optional(value_pattern, "Value")
        if present and value is not None:
            if not isinstance(value, str):
                value = str(value)
            if value:
                return _clean_text(value, MAX_VALUE_CHARS)
    text_pattern = _get_pattern(control, "text")
    text = _textpattern_text(text_pattern, MAX_VALUE_CHARS)
    if text:
        return _clean_text(text, MAX_VALUE_CHARS)
    legacy_pattern = _get_pattern(control, "legacy")
    if legacy_pattern is not None:
        present, value = _read_optional(legacy_pattern, "Value")
        if present and value is not None:
            if not isinstance(value, str):
                value = str(value)
            if value:
                return _clean_text(value, MAX_VALUE_CHARS)
    return ""


def _current_text(
    control: Any,
    *,
    value_pattern: Any | None = None,
    text_pattern: Any | None = None,
    legacy_pattern: Any | None = None,
    max_chars: int,
) -> str | object | None:
    if value_pattern is not None:
        present, value = _read_optional(value_pattern, "Value")
        if present and value is not None:
            return value if isinstance(value, str) else str(value)
    if text_pattern is not None:
        text = _textpattern_text(text_pattern, max_chars + 1)
        if text is not None:
            if len(text) > max_chars:
                return _TOO_LARGE
            return text
    if legacy_pattern is not None:
        present, value = _read_optional(legacy_pattern, "Value")
        if present and value is not None:
            return value if isinstance(value, str) else str(value)
    return None


def _texts_equal(first: str, second: str) -> bool:
    def normalize(value: str) -> str:
        return value.replace("\r\n", "\n").replace("\r", "\n")

    return normalize(first) == normalize(second)


def _verify_text(
    control: Any,
    *,
    value_pattern: Any | None,
    text_pattern: Any | None,
    legacy_pattern: Any | None,
    expected: str,
) -> bool:
    limit = max(MAX_APPEND_TEXT, len(expected) + 16)
    for attempt in range(3):
        current = _current_text(
            control,
            value_pattern=value_pattern,
            text_pattern=text_pattern,
            legacy_pattern=legacy_pattern,
            max_chars=limit,
        )
        if isinstance(current, str) and _texts_equal(current, expected):
            return True
        if attempt < 2:
            time.sleep(0.02)
    return False


def _run_action(perform, callback):
    """Run the final UIA side effect through an optional session fence."""
    if perform is None:
        return True, callback()
    return perform(callback)


def _focus_control(control: Any) -> bool:
    setter = _read_attr(control, "SetFocus", None)
    if not callable(setter):
        return False
    try:
        return _pattern_success(setter())
    except Exception:
        return False


def _try_press_way(control: Any, way: str) -> tuple[bool, bool, str]:
    """Return (pattern_attempted, succeeded, via_or_error)."""

    if way == "focus":
        if _focus_control(control):
            return True, True, "ax-focus"
        return True, False, "no_ax_action: focus failed"

    pattern = _get_pattern(control, way)
    if pattern is None:
        return False, False, ""

    if way == "invoke":
        attempted, ok = _pattern_call(pattern, "Invoke")
        return attempted, ok, "ax-press" if ok else "no_ax_action: invoke failed"
    if way == "toggle":
        attempted, ok = _pattern_call(pattern, "Toggle")
        return attempted, ok, "ax-press" if ok else "no_ax_action: toggle failed"
    if way == "selection":
        attempted, ok = _pattern_call(pattern, "Select")
        return attempted, ok, "ax-press" if ok else "no_ax_action: select failed"
    if way == "expand":
        state = _read_attr(pattern, "ExpandCollapseState", None)
        method = "Collapse" if state == 1 else "Expand"
        attempted, ok = _pattern_call(pattern, method)
        return attempted, ok, "ax-press" if ok else "no_ax_action: expand failed"
    if way == "legacy":
        attempted, ok = _pattern_call(pattern, "DoDefaultAction")
        return attempted, ok, "ax-press" if ok else "no_ax_action: default action failed"
    return False, False, ""


def _press_ways(role: str, *, allow_focus: bool, invoke_first: bool) -> tuple[str, ...]:
    if allow_focus and role in {"AXTextField", "AXTextArea", "AXSearchField"}:
        return ("focus",)
    if role == "AXCheckBox":
        ways = ("toggle", "invoke", "legacy")
    elif role in {"AXRadioButton", "AXTab", "AXRow", "AXCell"}:
        ways = ("selection", "invoke", "legacy")
    elif role in {"AXComboBox", "AXPopUpButton", "AXMenuButton"}:
        ways = ("expand", "invoke", "toggle", "selection", "legacy")
    else:
        ways = ("invoke", "toggle", "selection", "expand", "legacy")
    if allow_focus and role in _FOCUSABLE_TEXT_ROLES:
        ways = (*ways, "focus")
    if invoke_first and ways and ways[0] != "invoke":
        ways = ("invoke",) + tuple(way for way in ways if way != "invoke")
    return ways


def _perform_press(
    control: Any,
    role: str,
    *,
    allow_focus: bool,
    invoke_first: bool = False,
    perform=None,
) -> tuple[dict[str, Any], bool]:
    attempted_any = False
    last_error = "no_ax_action: the element has no non-activating press pattern"
    for way in _press_ways(role, allow_focus=allow_focus, invoke_first=invoke_first):
        allowed, outcome = _run_action(perform, lambda: _try_press_way(control, way))
        if not allowed:
            return {"ok": False, "error": "interrupted"}, attempted_any
        attempted, ok, result = outcome
        attempted_any = attempted_any or attempted
        if ok:
            return {"ok": True, "via": result}, True
        if attempted:
            last_error = result
    if attempted_any:
        return {"ok": False, "error": last_error}, True
    return {"ok": False, "error": last_error}, False


def _type_text(control: Any, text: str, *, perform=None) -> dict[str, Any]:
    value_pattern = _get_pattern(control, "value")
    text_pattern = _get_pattern(control, "text")
    legacy_pattern = _get_pattern(control, "legacy")

    if value_pattern is not None:
        present, read_only = _read_optional(value_pattern, "IsReadOnly")
        if present and bool(read_only):
            return {"ok": False, "error": "no_ax_action: the field is read-only"}
        before = _current_text(
            control,
            value_pattern=value_pattern,
            text_pattern=text_pattern,
            max_chars=MAX_APPEND_TEXT,
        )
        if before is _TOO_LARGE:
            return {"ok": False, "error": "no_ax_action: field is too large to append safely"}
        if before is None:
            return {"ok": False, "error": "no_ax_action: cannot read the current field value"}
        wanted = f"{before}{text}"
        allowed, (_attempted, accepted) = _run_action(
            perform, lambda: _pattern_call(value_pattern, "SetValue", wanted)
        )
        if not allowed:
            return {"ok": False, "error": "interrupted"}
        if accepted:
            if _verify_text(
                control,
                value_pattern=value_pattern,
                text_pattern=text_pattern,
                legacy_pattern=None,
                expected=wanted,
            ):
                return {"ok": True, "via": "ax-value"}
            return {"ok": False, "error": "no_ax_action: the field did not take the text"}

    if legacy_pattern is None:
        return {
            "ok": False,
            "error": "no_ax_action: the element has no non-activating text setter",
        }

    before = _current_text(
        control,
        value_pattern=value_pattern,
        text_pattern=text_pattern,
        legacy_pattern=legacy_pattern,
        max_chars=MAX_APPEND_TEXT,
    )
    if before is _TOO_LARGE:
        return {"ok": False, "error": "no_ax_action: field is too large to append safely"}
    if before is None:
        return {"ok": False, "error": "no_ax_action: cannot read the current field value"}
    wanted = f"{before}{text}"
    allowed, (_attempted, accepted) = _run_action(
        perform, lambda: _pattern_call(legacy_pattern, "SetValue", wanted)
    )
    if not allowed:
        return {"ok": False, "error": "interrupted"}
    if not accepted:
        return {"ok": False, "error": "no_ax_action: the element did not accept the text"}
    if _verify_text(
        control,
        value_pattern=value_pattern,
        text_pattern=text_pattern,
        legacy_pattern=legacy_pattern,
        expected=wanted,
    ):
        return {"ok": True, "via": "ax-value"}
    return {"ok": False, "error": "no_ax_action: the field did not take the text"}


def _element_bounds(element: dict[str, Any]) -> tuple[int, int, int, int] | None:
    values = [_as_int(element.get(key)) for key in ("x", "y", "w", "h")]
    if any(value is None for value in values):
        return None
    x, y, w, h = (int(value) for value in values)  # type: ignore[arg-type]
    if w <= 0 or h <= 0:
        return None
    return x, y, w, h


def _element_signature(
    element: dict[str, Any],
) -> tuple[str, str, str, int, int, int, int] | None:
    if not isinstance(element, dict):
        return None
    role = _clean_text(element.get("role", ""), 64)
    bounds = _element_bounds(element)
    if not role or bounds is None:
        return None
    title = _clean_text(element.get("title", ""), MAX_VALUE_CHARS)
    ident = _clean_text(element.get("id", ""), MAX_VALUE_CHARS)
    return (role, title, ident, *bounds)


def _element_n(element: dict[str, Any]) -> int | None:
    return _as_int(element.get("n"))


def _provided_runtime_id(element: dict[str, Any]) -> tuple[int, ...]:
    raw = element.get("runtime_id", element.get("runtimeid"))
    if raw is None:
        return ()
    try:
        return tuple(int(value) for value in raw)
    except Exception:
        return ()


def _command_parts(cmd: Any) -> tuple[str, dict[str, Any]] | None:
    if hasattr(cmd, "verb") and hasattr(cmd, "args"):
        verb = getattr(cmd, "verb")
        args = getattr(cmd, "args")
        if isinstance(verb, str) and isinstance(args, dict):
            return verb.lower(), dict(args)
        return None
    if isinstance(cmd, dict):
        verb = cmd.get("verb")
        if isinstance(verb, str):
            raw_args = cmd.get("args")
            if isinstance(raw_args, dict):
                args = dict(raw_args)
            else:
                excluded = {
                    "verb",
                    "args",
                    "cmd_id",
                    "line",
                    "mode",
                    "seq",
                    "frame_seq",
                    "target",
                }
                args = {key: value for key, value in cmd.items() if key not in excluded}
            if isinstance(cmd.get("element"), dict) and "element" not in args:
                args["element"] = cmd["element"]
            return verb.lower(), args
        if isinstance(cmd.get("line"), str):
            return _parse_line_command(
                cmd["line"],
                cmd.get("element"),
                cmd.get("table"),
            )
    if isinstance(cmd, str):
        return _parse_line_command(cmd)
    return None


def _parse_line_command(
    line: str,
    element: Any = None,
    table: Any = None,
) -> tuple[str, dict[str, Any]] | None:
    if not isinstance(line, str):
        return None
    try:
        from .commands import parse_line

        elements: Any = None
        if isinstance(element, dict):
            n = _element_n(element)
            if n is not None:
                class _ElementStore(dict):
                    pass

                elements = _ElementStore({n: element})
                elements.table = table
        parsed = parse_line(line, elements=elements)
    except Exception:
        return None
    verb = getattr(parsed, "verb", None)
    args = getattr(parsed, "args", None)
    if not isinstance(verb, str) or not isinstance(args, dict):
        return None
    return verb.lower(), dict(args)


def _scroll_amount(delta: int) -> int:
    # UIA ScrollAmount: LargeDecrement=0, SmallDecrement=1,
    # NoAmount=2, LargeIncrement=3, SmallIncrement=4.
    if delta == 0:
        return 2
    large = abs(delta) >= 120
    if delta > 0:
        return 3 if large else 4
    return 0 if large else 1


# ------------------------------------------------------------- Accessibility


_UIA_THREAD_STATE = threading.local()


def _ensure_uia_thread(auto: Any) -> None:
    if getattr(_UIA_THREAD_STATE, "module", None) is auto:
        return
    initializer = _read_attr(auto, "InitializeUIAutomationInCurrentThread", None)
    if callable(initializer):
        try:
            initializer()
        except Exception:
            # COM may already be initialized in a different apartment.
            pass
    _UIA_THREAD_STATE.module = auto


class Accessibility:
    """Target-bound UIA reads and non-activating element actions."""

    def __init__(
        self,
        *,
        uiautomation_module: Any | None = None,
        win32_api: Any | None = None,
    ) -> None:
        self._uiautomation_module = uiautomation_module
        self._win32_api_override = win32_api
        self._contexts: deque[_ElementContext] = deque(maxlen=MAX_CONTEXTS)
        self._lock = threading.RLock()

    def _api(self) -> Any | None:
        if self._win32_api_override is not None:
            return self._win32_api_override
        return _win32_api()

    def _target_valid(self, target: Target) -> bool:
        return _validate_target_with_api(target, self._api())

    def _auto(self) -> Any | None:
        if self._uiautomation_module is not None:
            _ensure_uia_thread(self._uiautomation_module)
            return self._uiautomation_module
        if sys.platform != "win32":
            return None
        try:
            import uiautomation as auto
        except Exception:
            return None
        _ensure_uia_thread(auto)
        return auto

    def _roots(self, auto: Any, target: Target) -> list[Any]:
        windows = _target_window_records(target, self._api())
        roots: list[Any] = []
        resolver = _read_attr(auto, "ControlFromHandle", None)
        if not callable(resolver):
            return roots
        for window in windows:
            root = _safe_call(resolver, window["ax_root"], default=None)
            if root is not None:
                roots.append(root)
        return roots

    def _append_context(
        self,
        target: Target,
        region: tuple[float, float, float, float],
        size: tuple[float, float],
        entries: list[tuple[_Candidate, tuple[int, int, int, int]]],
    ) -> None:
        by_n: dict[int, _CachedElement] = {}
        by_signature: dict[
            tuple[str, str, str, int, int, int, int], _CachedElement
        ] = {}
        for n, (candidate, frame_rect) in enumerate(entries, start=1):
            signature = (
                candidate.role,
                candidate.title,
                candidate.ident,
                *frame_rect,
            )
            cached = _CachedElement(
                n=n,
                signature=signature,
                runtime_id=_runtime_id(candidate.control),
                screen_rect=candidate.screen_rect or (0, 0, 0, 0),
                region=region,
                size=size,
            )
            by_n[n] = cached
            by_signature.setdefault(signature, cached)
        key = _target_key(target)
        if key is None:
            return
        self._contexts.append(
            _ElementContext(
                target_key=key,
                region=region,
                size=size,
                by_n=by_n,
                by_signature=by_signature,
            )
        )

    def _lookup_context(
        self,
        target: Target,
        element: dict[str, Any],
        signature: tuple[str, str, str, int, int, int, int],
    ) -> tuple[str, _CachedElement | None]:
        key = _target_key(target)
        if key is None:
            return "none", None
        n = _element_n(element)
        for context in reversed(self._contexts):
            if context.target_key != key:
                continue
            if n is not None and n in context.by_n:
                cached = context.by_n[n]
                if cached.signature == signature:
                    return "ok", cached
            cached = context.by_signature.get(signature)
            if cached is not None:
                return "ok", cached
        if n is not None:
            for context in reversed(self._contexts):
                if context.target_key == key and n in context.by_n:
                    return "stale", None
        return "none", None

    def elements(
        self,
        target: Target,
        region: list[int] | tuple[int, int, int, int],
        size: list[int] | tuple[int, int],
    ) -> list[dict[str, Any]]:
        """Return a numbered, protocol-shaped element table for ``target``."""

        normalized = _normalize_region_size(region, size)
        if normalized is None or not self._target_valid(target):
            return []
        region_values, size_values = normalized
        auto = self._auto()
        if auto is None:
            return []

        with self._lock:
            roots = self._roots(auto, target)
            if not roots:
                self._append_context(target, region_values, size_values, [])
                return []
            candidates = _walk_target(target, roots)
            frame_width, frame_height = size_values
            eligible: list[
                tuple[_Candidate, tuple[int, int, int, int]]
            ] = []
            for candidate in candidates:
                if candidate.role not in _OUTPUT_ROLES:
                    continue
                if candidate.screen_rect is None:
                    continue
                frame_rect = _to_frame(
                    candidate.screen_rect,
                    region_values,
                    size_values,
                )
                x, y, width, height = frame_rect
                if width <= 0 or height <= 0:
                    continue
                center_x = x + width / 2.0
                center_y = y + height / 2.0
                if not (
                    0 <= center_x < frame_width
                    and 0 <= center_y < frame_height
                ):
                    continue
                eligible.append((candidate, frame_rect))

            def sort_key(
                item: tuple[_Candidate, tuple[int, int, int, int]]
            ) -> tuple[int, int, int, int]:
                candidate, frame_rect = item
                if candidate.role in _ACTIONABLE_ROLES:
                    group = 0 if candidate.enabled else 1
                else:
                    group = 2
                return (group, frame_rect[1], frame_rect[0], candidate.order)

            eligible.sort(key=sort_key)
            selected = eligible[:MAX_ELEMENTS]
            output: list[dict[str, Any]] = []
            for n, (candidate, frame_rect) in enumerate(selected, start=1):
                x, y, width, height = frame_rect
                output.append(
                    {
                        "n": n,
                        "role": candidate.role,
                        "title": candidate.title,
                        "id": candidate.ident,
                        "value": _read_value(candidate.control, candidate.role),
                        "enabled": bool(candidate.enabled),
                        "x": int(x),
                        "y": int(y),
                        "w": int(width),
                        "h": int(height),
                    }
                )
            self._append_context(target, region_values, size_values, selected)
            return output

    def _matching_controls(
        self,
        target: Target,
        element: dict[str, Any],
        cached: _CachedElement | None,
        candidates: list[_Candidate],
        signature: tuple[str, str, str, int, int, int, int],
    ) -> list[tuple[_Candidate, tuple[int, ...]]]:
        role, title, ident, rx, ry, rw, rh = signature
        expected_bounds = (rx, ry, rw, rh)
        provided = _provided_runtime_id(element)
        matches: list[tuple[_Candidate, tuple[int, ...]]] = []
        for candidate in candidates:
            if (
                candidate.role != role
                or candidate.title != title
                or candidate.ident != ident
                or candidate.screen_rect is None
            ):
                continue
            runtime_id = _runtime_id(candidate.control)
            if cached is not None:
                if cached.runtime_id and runtime_id != cached.runtime_id:
                    continue
                if not _rects_near(candidate.screen_rect, cached.screen_rect):
                    continue
                mapped = _to_frame(
                    candidate.screen_rect,
                    cached.region,
                    cached.size,
                )
                if not _rects_near(mapped, expected_bounds):
                    continue
            elif provided and runtime_id != provided:
                continue
            matches.append((candidate, runtime_id))
        return matches

    def act(
        self,
        target: Target,
        element: dict[str, Any],
        verb: str,
        text: str = "",
        *,
        perform=None,
        allow_focus: bool = True,
    ) -> dict[str, Any]:
        """Act on a listed element using UIA patterns and re-check it first."""

        if verb not in {"el_press", "el_focus", "el_type"}:
            return {"ok": False, "error": f"bad_command: unknown element verb {verb!r}"}
        if not isinstance(element, dict):
            return {"ok": False, "error": "bad_command: element must be a dict"}
        signature = _element_signature(element)
        if signature is None:
            return {"ok": False, "error": "bad_command: invalid element bounds or role"}
        if verb == "el_type":
            if not isinstance(text, str) or not text:
                return {"ok": False, "error": "bad_command: type text is required"}
            if len(text) > MAX_TYPE_CHARS:
                return {"ok": False, "error": "bad_command: type text is too long"}
        if not self._target_valid(target):
            return {"ok": False, "error": "invalid_target"}
        auto = self._auto()
        if auto is None:
            return {"ok": False, "error": "uia_backend_unavailable"}

        with self._lock:
            state, cached = self._lookup_context(target, element, signature)
            if state == "stale":
                return {"ok": False, "error": "stale_target"}
            roots = self._roots(auto, target)
            if not roots:
                return {"ok": False, "error": "stale_target"}
            candidates = _walk_target(target, roots)
            matches = self._matching_controls(
                target,
                element,
                cached,
                candidates,
                signature,
            )
            if not matches:
                return {"ok": False, "error": "stale_target"}
            distinct_ids = {runtime_id for _candidate, runtime_id in matches}
            if len(distinct_ids) > 1:
                return {"ok": False, "error": "stale_target"}
            if cached is not None and cached.runtime_id:
                preferred = [
                    pair
                    for pair in matches
                    if pair[1] == cached.runtime_id
                ]
                if preferred:
                    matches = preferred
            selected = matches[0][0]
            if not self._target_valid(target):
                return {"ok": False, "error": "stale_target"}
            if not selected.enabled:
                return {"ok": False, "error": "element_disabled"}

            if verb == "el_focus":
                allowed, focused = _run_action(perform, lambda: _focus_control(selected.control))
                if not allowed:
                    return {"ok": False, "error": "interrupted"}
                if focused:
                    return {"ok": True, "via": "ax-focus"}
                return {"ok": False, "error": "no_ax_action: focus failed"}
            if verb == "el_press":
                result, _attempted = _perform_press(
                    selected.control,
                    selected.role,
                    allow_focus=allow_focus,
                    perform=perform,
                )
                return result
            return _type_text(selected.control, text, perform=perform)

    def background(
        self,
        target: Target,
        cmd: Any,
        region: list[int] | tuple[int, int, int, int],
        size: list[int] | tuple[int, int],
        *,
        perform=None,
    ) -> dict[str, Any]:
        """Run a non-activating command in background mode without input fallback."""

        normalized = _normalize_region_size(region, size)
        if normalized is None:
            return {"ok": False, "error": "bad_command: invalid region or frame size"}
        region_values, size_values = normalized
        parts = _command_parts(cmd)
        if parts is None:
            return {"ok": False, "error": "bad_command: invalid background command"}
        verb, args = parts

        if verb in {"el_press", "click"} and isinstance(args.get("element"), dict):
            return self.act(
                target,
                args["element"],
                "el_press",
                perform=perform,
                allow_focus=False,
            )
        if verb in {"el_type", "type"} and isinstance(args.get("element"), dict):
            return self.act(
                target,
                args["element"],
                "el_type",
                str(args.get("text", "")),
                perform=perform,
            )
        if verb in {"el_focus", "focus"}:
            return {
                "ok": False,
                "error": "background_unsupported: focus can change the foreground window",
            }

        if not self._target_valid(target):
            return {"ok": False, "error": "invalid_target"}
        auto = self._auto()
        if auto is None:
            return {"ok": False, "error": "uia_backend_unavailable"}

        with self._lock:
            roots = self._roots(auto, target)
            if not roots:
                return {"ok": False, "error": "no_target_window"}

            if verb == "click":
                return self._background_click(
                    target,
                    args,
                    region_values,
                    size_values,
                    roots,
                    perform,
                )
            if verb == "type":
                return self._background_type(
                    target,
                    args,
                    roots,
                    perform,
                )
            if verb == "scroll":
                return self._background_scroll(
                    target,
                    args,
                    region_values,
                    size_values,
                    roots,
                    perform,
                )
            return {
                "ok": False,
                "error": f"background_unsupported: {verb} cannot avoid foreground input",
            }

    def _background_click(
        self,
        target: Target,
        args: dict[str, Any],
        region: tuple[float, float, float, float],
        size: tuple[float, float],
        roots: list[Any],
        perform=None,
    ) -> dict[str, Any]:
        x = _as_int(args.get("x"))
        y = _as_int(args.get("y"))
        if x is None or y is None:
            return {"ok": False, "error": "bad_command: click needs integer x and y"}
        frame_width, frame_height = size
        if not (0 <= x < frame_width and 0 <= y < frame_height):
            return {"ok": False, "error": "bad_command: point outside the frame"}
        button = str(args.get("button", "left")).lower()
        count = _as_int(args.get("count", 1))
        if button != "left" or count != 1:
            return {
                "ok": False,
                "error": "background_unsupported: only a single left click can be invoked",
            }

        screen_x, screen_y = _frame_to_screen(x, y, region, size)
        candidates = _walk_target(target, roots)
        hits = [
            candidate
            for candidate in candidates
            if candidate.role in _ACTIONABLE_ROLES
            and _rect_contains(candidate.screen_rect, screen_x, screen_y)
        ]
        hits.sort(
            key=lambda candidate: (
                -candidate.depth,
                (candidate.screen_rect[2] * candidate.screen_rect[3])
                if candidate.screen_rect
                else 0,
                candidate.order,
            )
        )
        if not hits:
            return {"ok": False, "error": "no_ax_action: no actionable element at point"}
        if not self._target_valid(target):
            return {"ok": False, "error": "invalid_target"}
        for candidate in hits:
            if not candidate.enabled:
                return {"ok": False, "error": "element_disabled"}
            result, attempted = _perform_press(
                candidate.control,
                candidate.role,
                allow_focus=False,
                invoke_first=True,
                perform=perform,
            )
            if result.get("ok"):
                return result
            if attempted:
                return result
        return {"ok": False, "error": "no_ax_action: the element has no safe press pattern"}

    def _background_type(
        self,
        target: Target,
        args: dict[str, Any],
        roots: list[Any],
        perform=None,
    ) -> dict[str, Any]:
        text = args.get("text", "")
        if not isinstance(text, str) or not text:
            return {"ok": False, "error": "bad_command: type text is required"}
        if len(text) > MAX_TYPE_CHARS:
            return {"ok": False, "error": "bad_command: type text is too long"}
        candidates = _walk_target(target, roots, read_focus=True)
        focused = [
            candidate
            for candidate in candidates
            if candidate.focused
            and candidate.role in _FOCUSABLE_TEXT_ROLES
        ]
        focused.sort(key=lambda candidate: (-candidate.depth, candidate.order))
        if not focused:
            return {
                "ok": False,
                "error": "no_focused_element: no focused text field belongs to the target",
            }
        selected = focused[0]
        if not self._target_valid(target):
            return {"ok": False, "error": "invalid_target"}
        if not selected.enabled:
            return {"ok": False, "error": "element_disabled"}
        return _type_text(selected.control, text, perform=perform)

    def _background_scroll(
        self,
        target: Target,
        args: dict[str, Any],
        region: tuple[float, float, float, float],
        size: tuple[float, float],
        roots: list[Any],
        perform=None,
    ) -> dict[str, Any]:
        x = _as_int(args.get("x"))
        y = _as_int(args.get("y"))
        dx = _as_int(args.get("dx"))
        dy = _as_int(args.get("dy"))
        if any(value is None for value in (x, y, dx, dy)):
            return {"ok": False, "error": "bad_command: scroll needs integer x, y, dx, dy"}
        assert x is not None and y is not None and dx is not None and dy is not None
        if dx == 0 and dy == 0:
            return {"ok": False, "error": "bad_command: scroll delta is zero"}
        frame_width, frame_height = size
        if not (0 <= x < frame_width and 0 <= y < frame_height):
            return {"ok": False, "error": "bad_command: point outside the frame"}
        screen_x, screen_y = _frame_to_screen(x, y, region, size)
        candidates = _walk_target(target, roots)
        hits = [
            candidate
            for candidate in candidates
            if _rect_contains(candidate.screen_rect, screen_x, screen_y)
        ]
        hits.sort(
            key=lambda candidate: (
                -candidate.depth,
                (candidate.screen_rect[2] * candidate.screen_rect[3])
                if candidate.screen_rect
                else 0,
                candidate.order,
            )
        )
        horizontal_amount = _scroll_amount(dx)
        vertical_amount = _scroll_amount(dy)
        for candidate in hits:
            pattern = _get_pattern(candidate.control, "scroll")
            if pattern is None:
                continue
            if dx and not bool(_read_attr(pattern, "HorizontallyScrollable", True)):
                continue
            if dy and not bool(_read_attr(pattern, "VerticallyScrollable", True)):
                continue
            if not self._target_valid(target):
                return {"ok": False, "error": "invalid_target"}
            allowed, (_attempted, ok) = _run_action(
                perform,
                lambda: _pattern_call(pattern, "Scroll", horizontal_amount, vertical_amount),
            )
            if not allowed:
                return {"ok": False, "error": "interrupted"}
            if ok:
                return {"ok": True, "via": "ax-scroll"}
        return {
            "ok": False,
            "error": "no_ax_action: no scrollable element at point",
        }
