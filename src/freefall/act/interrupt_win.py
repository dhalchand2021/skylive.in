"""Windows low-level input hooks: WH_KEYBOARD_LL + WH_MOUSE_LL (ctypes).

Listen-only: the hooks always call CallNextHookEx and never modify or block
events. Our own injected events carry OUR_TAG in dwExtraInfo and are ignored
by the shared UserInputMonitor.handle logic.
"""

from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes

from .._win32 import OUR_TAG

WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14

WM_QUIT = 0x0012

WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105

WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_RBUTTONDOWN = 0x0204
WM_MBUTTONDOWN = 0x0207
WM_MOUSEWHEEL = 0x020A
WM_XBUTTONDOWN = 0x020B
WM_MOUSEHWHEEL = 0x020E

LRESULT = ctypes.c_ssize_t
ULONG_PTR = ctypes.c_size_t

MOUSE_KINDS = {
    WM_MOUSEMOVE: "mouse_move",
    WM_LBUTTONDOWN: "mouse_down",
    WM_RBUTTONDOWN: "mouse_down",
    WM_MBUTTONDOWN: "mouse_down",
    WM_XBUTTONDOWN: "mouse_down",
    WM_MOUSEWHEEL: "scroll",
    WM_MOUSEHWHEEL: "scroll",
}


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wintypes.POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)


def key_event(wparam: int, info: KBDLLHOOKSTRUCT) -> tuple[str, int, bool] | None:
    """(kind, virtual-key code, tagged) for key-down events, else None."""
    if wparam not in (WM_KEYDOWN, WM_SYSKEYDOWN):
        return None
    return "key_down", int(info.vkCode), int(info.dwExtraInfo) == OUR_TAG


def mouse_event(wparam: int, info: MSLLHOOKSTRUCT) -> tuple | None:
    """Mouse event kind and tag, plus physical pointer coordinates for motion."""
    kind = MOUSE_KINDS.get(wparam)
    if kind is None:
        return None
    tagged = int(info.dwExtraInfo) == OUR_TAG
    if kind == "mouse_move":
        return kind, tagged, float(info.pt.x), float(info.pt.y)
    return kind, tagged


def _api():
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
    user32.SetWindowsHookExW.restype = wintypes.HANDLE
    user32.UnhookWindowsHookEx.argtypes = [wintypes.HANDLE]
    user32.UnhookWindowsHookEx.restype = wintypes.BOOL
    user32.CallNextHookEx.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
    user32.CallNextHookEx.restype = LRESULT
    user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    user32.GetMessageW.restype = ctypes.c_int
    user32.PeekMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG),
        wintypes.HWND,
        wintypes.UINT,
        wintypes.UINT,
        wintypes.UINT,
    ]
    user32.PeekMessageW.restype = wintypes.BOOL
    user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostThreadMessageW.restype = wintypes.BOOL
    kernel32.GetCurrentThreadId.argtypes = []
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HANDLE
    return user32, kernel32


def _stop_requested(monitor) -> bool:
    event = getattr(monitor, "_stop_requested", None)
    return bool(event is not None and event.is_set())


def run_hook(monitor) -> None:
    """Install both hooks on the calling thread and pump messages until stopped."""
    if monitor.error or _stop_requested(monitor):
        monitor._ready.set()
        return
    user32, kernel32 = _api()
    msg = wintypes.MSG()
    # Create this thread's message queue before another thread can post WM_QUIT.
    user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)

    def keyboard_proc(n_code, wparam, lparam):
        if n_code >= 0:
            try:
                parsed = key_event(int(wparam), KBDLLHOOKSTRUCT.from_address(int(lparam)))
                if parsed:
                    kind, keycode, tagged = parsed
                    monitor.handle(kind, keycode, tagged)
            except Exception:
                pass
        return user32.CallNextHookEx(None, n_code, wparam, lparam)

    def mouse_proc(n_code, wparam, lparam):
        if n_code >= 0:
            try:
                parsed = mouse_event(int(wparam), MSLLHOOKSTRUCT.from_address(int(lparam)))
                if parsed:
                    kind, tagged, *position = parsed
                    monitor.handle(kind, None, tagged, position=tuple(position) if position else None)
            except Exception:
                pass
        return user32.CallNextHookEx(None, n_code, wparam, lparam)

    kb_proc = HOOKPROC(keyboard_proc)
    mouse_proc_ref = HOOKPROC(mouse_proc)
    hmod = kernel32.GetModuleHandleW(None)
    h_keyboard = user32.SetWindowsHookExW(WH_KEYBOARD_LL, kb_proc, hmod, 0)
    if not h_keyboard:
        monitor.error = f"could not install keyboard hook (Windows error {ctypes.get_last_error()})"
        monitor._ready.set()
        return
    if monitor.error or _stop_requested(monitor):
        user32.UnhookWindowsHookEx(h_keyboard)
        monitor._ready.set()
        return
    h_mouse = user32.SetWindowsHookExW(WH_MOUSE_LL, mouse_proc_ref, hmod, 0)
    if not h_mouse:
        err = ctypes.get_last_error()
        user32.UnhookWindowsHookEx(h_keyboard)
        monitor.error = f"could not install mouse hook (Windows error {err})"
        monitor._ready.set()
        return
    # Both callback objects stay in this stack frame until we unhook.
    thread_id = int(kernel32.GetCurrentThreadId())
    registered = False
    try:
        lock = getattr(monitor, "_hook_lock", None)
        if lock is None:
            if not monitor.error and not _stop_requested(monitor):
                monitor._hook_thread_id = thread_id
                registered = True
        else:
            with lock:
                if not monitor.error and not _stop_requested(monitor):
                    monitor._hook_thread_id = thread_id
                    registered = True
        monitor._ready.set()
        while registered and not monitor.error and not _stop_requested(monitor):
            ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if ret == -1:
                raise ctypes.WinError(ctypes.get_last_error())
            if ret == 0:
                break
    finally:
        user32.UnhookWindowsHookEx(h_keyboard)
        user32.UnhookWindowsHookEx(h_mouse)
        lock = getattr(monitor, "_hook_lock", None)
        if lock is None:
            if getattr(monitor, "_hook_thread_id", None) == thread_id:
                monitor._hook_thread_id = None
        else:
            with lock:
                if getattr(monitor, "_hook_thread_id", None) == thread_id:
                    monitor._hook_thread_id = None


def stop_hook(monitor) -> None:
    event = getattr(monitor, "_stop_requested", None)
    if event is None:
        event = threading.Event()
        monitor._stop_requested = event
    event.set()
    lock = getattr(monitor, "_hook_lock", None)
    if lock is None:
        thread_id = getattr(monitor, "_hook_thread_id", None)
    else:
        with lock:
            thread_id = getattr(monitor, "_hook_thread_id", None)
    if not thread_id:
        return
    user32, _kernel32 = _api()
    if not user32.PostThreadMessageW(int(thread_id), WM_QUIT, 0, 0):
        return
    thread = getattr(monitor, "_thread", None)
    if thread is not None and thread.is_alive() and thread is not threading.current_thread():
        thread.join(timeout=2.0)
    if thread is not None and thread.is_alive():
        return
    if lock is None:
        if getattr(monitor, "_hook_thread_id", None) == thread_id:
            monitor._hook_thread_id = None
    else:
        with lock:
            if getattr(monitor, "_hook_thread_id", None) == thread_id:
                monitor._hook_thread_id = None
