"""Controlled in-process Win32 window used by accessibility tests.

The fixture owns every control it creates: a standard button, a text edit, a
password edit, a static label, and a list box. It never reads or sends input
to any other application.
"""
from __future__ import annotations

import itertools
import os
import sys
import threading
from typing import Any

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _LRESULT = ctypes.c_ssize_t
    _WNDPROC = ctypes.WINFUNCTYPE(
        _LRESULT,
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    )

    _WS_EX_TOOLWINDOW = 0x00000080
    _WS_OVERLAPPEDWINDOW = 0x00CF0000
    _WS_VISIBLE = 0x10000000
    _WS_CHILD = 0x40000000
    _WS_VISIBLE_CHILD = 0x10000000
    _WS_BORDER = 0x00800000
    _WS_VSCROLL = 0x00200000
    _WS_HSCROLL = 0x00100000
    _ES_AUTOHSCROLL = 0x0080
    _ES_PASSWORD = 0x0020
    _LBS_NOTIFY = 0x0001
    _LBS_SORT = 0x0002
    _SW_SHOWNA = 8
    _WM_SETTEXT = 0x000C
    _WM_GETTEXT = 0x000D
    _WM_CLOSE = 0x0010
    _WM_DESTROY = 0x0002
    _WM_COMMAND = 0x0111
    _LB_ADDSTRING = 0x0180
    _BN_CLICKED = 0

    _BUTTON_ID = 101
    _EDIT_ID = 102
    _PASSWORD_ID = 103
    _LISTBOX_ID = 104
    _LABEL_ID = 105

    _WINDOW_TITLE = "Freefall Accessibility Fixture"
    _EDIT_INITIAL = "Jev"
    _PASSWORD_SECRET = "hunter2"
    _LIST_ITEMS = (
        "alpha",
        "beta",
        "gamma",
        "delta",
        "epsilon",
        "zeta",
        "eta",
        "theta",
        "iota",
        "kappa",
        "lambda",
        "mu",
    )

    class _WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.UINT),
            ("style", wintypes.UINT),
            ("lpfnWndProc", _WNDPROC),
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

    _user32.DefWindowProcW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    _user32.DefWindowProcW.restype = _LRESULT
    _user32.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
    _user32.RegisterClassExW.restype = wintypes.ATOM
    _user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
    _user32.UnregisterClassW.restype = wintypes.BOOL
    _user32.CreateWindowExW.argtypes = [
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
    _user32.CreateWindowExW.restype = wintypes.HWND
    _user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.ShowWindow.restype = wintypes.BOOL
    _user32.UpdateWindow.argtypes = [wintypes.HWND]
    _user32.UpdateWindow.restype = wintypes.BOOL
    _user32.DestroyWindow.argtypes = [wintypes.HWND]
    _user32.DestroyWindow.restype = wintypes.BOOL
    _user32.PostMessageW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    _user32.PostMessageW.restype = wintypes.BOOL
    _user32.PostQuitMessage.argtypes = [ctypes.c_int]
    _user32.PostQuitMessage.restype = None
    _user32.GetMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG),
        wintypes.HWND,
        wintypes.UINT,
        wintypes.UINT,
    ]
    _user32.GetMessageW.restype = ctypes.c_int
    _user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _user32.TranslateMessage.restype = wintypes.BOOL
    _user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _user32.DispatchMessageW.restype = _LRESULT
    _user32.SetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPCWSTR]
    _user32.SetWindowTextW.restype = wintypes.BOOL
    _user32.SendMessageW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    _user32.SendMessageW.restype = ctypes.c_ssize_t
    _kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    _kernel32.GetModuleHandleW.restype = wintypes.HMODULE

    _class_counter = itertools.count(1)

    class NativeFixture:
        """A small native window running its message loop on a helper thread."""

        def __init__(self) -> None:
            self._ready = threading.Event()
            self._condition = threading.Condition()
            self._thread: threading.Thread | None = None
            self._wndproc: Any = None
            self._hinstance: int = 0
            self._class_name = ""
            self._hwnd = 0
            self._button = 0
            self._edit = 0
            self._password = 0
            self._listbox = 0
            self._label = 0
            self._clicks = 0
            self._error: str | None = None

        @property
        def hwnd(self) -> int:
            return self._hwnd

        @property
        def pid(self) -> int:
            return os.getpid()

        @property
        def button_hwnd(self) -> int:
            return self._button

        @property
        def edit_hwnd(self) -> int:
            return self._edit

        @property
        def password_hwnd(self) -> int:
            return self._password

        @property
        def listbox_hwnd(self) -> int:
            return self._listbox

        @property
        def clicks(self) -> int:
            with self._condition:
                return self._clicks

        def wait_for_clicks(self, expected: int, timeout: float = 2.0) -> bool:
            with self._condition:
                return self._condition.wait_for(
                    lambda: self._clicks >= expected,
                    timeout,
                )

        def start(self, timeout: float = 5.0) -> "NativeFixture":
            self._thread = threading.Thread(
                target=self._thread_main,
                name="freefall-windows-accessibility-fixture",
                daemon=True,
            )
            self._thread.start()
            if not self._ready.wait(timeout):
                raise RuntimeError("accessibility fixture did not start in time")
            if self._error:
                raise RuntimeError(self._error)
            if not self._hwnd:
                raise RuntimeError("accessibility fixture created no window")
            return self

        def stop(self, timeout: float = 5.0) -> None:
            thread = self._thread
            hwnd = self._hwnd
            if hwnd:
                _user32.PostMessageW(hwnd, _WM_CLOSE, 0, 0)
            if thread is not None:
                thread.join(timeout)
            self._thread = None

        def edit_text(self) -> str:
            return self._get_text(self._edit)

        def password_text(self) -> str:
            return self._get_text(self._password)

        def set_edit_text(self, text: str) -> None:
            buffer = ctypes.create_unicode_buffer(text)
            _user32.SendMessageW(
                self._edit,
                _WM_SETTEXT,
                0,
                ctypes.cast(buffer, ctypes.c_void_p).value,
            )

        def _get_text(self, hwnd: int) -> str:
            buffer = ctypes.create_unicode_buffer(4096)
            _user32.SendMessageW(
                hwnd,
                _WM_GETTEXT,
                len(buffer),
                ctypes.cast(buffer, ctypes.c_void_p).value,
            )
            return buffer.value

        def _window_proc(
            self,
            hwnd: int,
            message: int,
            wparam: int,
            lparam: int,
        ) -> int:
            if message == _WM_COMMAND:
                control_id = int(wparam) & 0xFFFF
                notification = (int(wparam) >> 16) & 0xFFFF
                if control_id == _BUTTON_ID and notification == _BN_CLICKED:
                    with self._condition:
                        self._clicks += 1
                        clicks = self._clicks
                        self._condition.notify_all()
                    _user32.SetWindowTextW(
                        hwnd,
                        f"{_WINDOW_TITLE} - clicked {clicks}",
                    )
                    return 0
            if message == _WM_CLOSE:
                _user32.DestroyWindow(hwnd)
                return 0
            if message == _WM_DESTROY:
                _user32.PostQuitMessage(0)
                return 0
            return _user32.DefWindowProcW(hwnd, message, wparam, lparam)

        def _create_child(
            self,
            class_name: str,
            text: str,
            style: int,
            x: int,
            y: int,
            width: int,
            height: int,
            control_id: int,
        ) -> int:
            hwnd = _user32.CreateWindowExW(
                0,
                class_name,
                text,
                _WS_CHILD | _WS_VISIBLE_CHILD | style,
                x,
                y,
                width,
                height,
                self._hwnd,
                control_id,
                self._hinstance,
                None,
            )
            if not hwnd:
                raise OSError(
                    f"CreateWindowExW({class_name!r}) failed: {ctypes.get_last_error()}"
                )
            return int(hwnd)

        def _thread_main(self) -> None:
            registered = False
            try:
                self._hinstance = int(_kernel32.GetModuleHandleW(None) or 0)
                self._class_name = (
                    f"FreefallAccessibilityFixture_{os.getpid()}_{next(_class_counter)}"
                )
                self._wndproc = _WNDPROC(self._window_proc)
                window_class = _WNDCLASSEXW()
                window_class.cbSize = ctypes.sizeof(_WNDCLASSEXW)
                window_class.lpfnWndProc = self._wndproc
                window_class.hInstance = self._hinstance
                window_class.hbrBackground = 6  # COLOR_WINDOW + 1
                window_class.lpszClassName = self._class_name
                if not _user32.RegisterClassExW(ctypes.byref(window_class)):
                    raise OSError(
                        f"RegisterClassExW failed: {ctypes.get_last_error()}"
                    )
                registered = True
                self._hwnd = int(
                    _user32.CreateWindowExW(
                        _WS_EX_TOOLWINDOW,
                        self._class_name,
                        _WINDOW_TITLE,
                        _WS_OVERLAPPEDWINDOW | _WS_VISIBLE,
                        60,
                        60,
                        580,
                        400,
                        None,
                        None,
                        self._hinstance,
                        None,
                    )
                    or 0
                )
                if not self._hwnd:
                    raise OSError(
                        f"CreateWindowExW failed: {ctypes.get_last_error()}"
                    )
                self._label = self._create_child(
                    "STATIC",
                    "Name",
                    _WS_BORDER,
                    20,
                    64,
                    100,
                    22,
                    _LABEL_ID,
                )
                self._button = self._create_child(
                    "BUTTON",
                    "Apply",
                    0,
                    20,
                    20,
                    110,
                    30,
                    _BUTTON_ID,
                )
                self._edit = self._create_child(
                    "EDIT",
                    _EDIT_INITIAL,
                    _ES_AUTOHSCROLL,
                    150,
                    20,
                    240,
                    28,
                    _EDIT_ID,
                )
                self._password = self._create_child(
                    "EDIT",
                    _PASSWORD_SECRET,
                    _ES_AUTOHSCROLL | _ES_PASSWORD,
                    150,
                    60,
                    240,
                    28,
                    _PASSWORD_ID,
                )
                self._listbox = self._create_child(
                    "LISTBOX",
                    "",
                    _WS_VSCROLL
                    | _WS_HSCROLL
                    | _LBS_NOTIFY
                    | _LBS_SORT,
                    20,
                    110,
                    370,
                    190,
                    _LISTBOX_ID,
                )
                for item in _LIST_ITEMS:
                    buffer = ctypes.create_unicode_buffer(item)
                    _user32.SendMessageW(
                        self._listbox,
                        _LB_ADDSTRING,
                        0,
                        ctypes.cast(buffer, ctypes.c_void_p).value,
                    )
                _user32.ShowWindow(self._hwnd, _SW_SHOWNA)
                _user32.UpdateWindow(self._hwnd)
                self._ready.set()

                message = wintypes.MSG()
                while _user32.GetMessageW(
                    ctypes.byref(message),
                    None,
                    0,
                    0,
                ) > 0:
                    _user32.TranslateMessage(ctypes.byref(message))
                    _user32.DispatchMessageW(ctypes.byref(message))
            except Exception as exc:
                self._error = f"{type(exc).__name__}: {exc}"
                self._ready.set()
            finally:
                hwnd = self._hwnd
                self._hwnd = 0
                if registered and hwnd:
                    # Destroying the top-level window also destroys its children.
                    _user32.DestroyWindow(hwnd)
                if registered:
                    _user32.UnregisterClassW(
                        self._class_name,
                        self._hinstance,
                    )

else:

    class NativeFixture:
        """Placeholder that keeps test collection working on non-Windows."""

        def __init__(self) -> None:
            raise RuntimeError("NativeFixture is only available on Windows")
