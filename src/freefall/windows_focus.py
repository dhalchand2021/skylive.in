"""Read-only Windows foreground lookup. Never request names or text values."""

import ctypes
from ctypes import wintypes
from pathlib import Path


def foreground() -> tuple[int, int, str]:
    user, kernel = ctypes.windll.user32, ctypes.windll.kernel32
    user.GetForegroundWindow.restype = wintypes.HWND
    hwnd = user.GetForegroundWindow()
    pid = wintypes.DWORD()
    if not hwnd or not user.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid)):
        raise RuntimeError("No foreground window")
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = kernel.OpenProcess(0x1000, False, pid.value)
    if not handle:
        raise RuntimeError("Cannot identify the foreground process")
    try:
        path = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(path))
        if not kernel.QueryFullProcessImageNameW(wintypes.HANDLE(handle), 0, path, ctypes.byref(size)):
            raise RuntimeError("Cannot identify the foreground executable")
        return hwnd, pid.value, Path(path.value).name.casefold()
    finally:
        kernel.CloseHandle(wintypes.HANDLE(handle))


def focus_id() -> tuple[int, int, tuple[int, ...]]:
    """Only keep identity, with no text, cached element or cross-thread COM object."""
    import comtypes
    from comtypes.client import CreateObject, GetModule

    comtypes.CoInitialize()
    try:
        api = GetModule("UIAutomationCore.dll")
        uia = CreateObject(api.CUIAutomation, interface=api.IUIAutomation)
        element = uia.GetFocusedElement()
        if not element or element.CurrentIsPassword:
            raise RuntimeError("No safe focused element")
        return element.CurrentProcessId, element.CurrentControlType, tuple(element.GetRuntimeId())
    finally:
        comtypes.CoUninitialize()


def speech_profile(choice: str, app: str) -> str:
    if choice != "auto":
        return choice
    if app.casefold() in {
        "code.exe",
        "cursor.exe",
        "windsurf.exe",
        "devenv.exe",
        "pycharm64.exe",
        "idea64.exe",
        "windowsterminal.exe",
    }:
        return "gigaam-gguf:dev"
    return "gigaam:v4-stream"


def still_target(expected: str, scroll: bool = False) -> bool:
    """Fail closed if the foreground identity, focus or modifiers changed."""
    import json

    try:
        if any(ctypes.windll.user32.GetAsyncKeyState(key) & 0x8000 for key in (16, 17, 18, 91, 92)):
            return False
        target = foreground()
        if scroll:
            api = ctypes.windll.user32
            point = wintypes.POINT()
            api.WindowFromPoint.restype = api.GetAncestor.restype = wintypes.HWND
            if not api.GetCursorPos(ctypes.byref(point)):
                return False
            owner = api.GetAncestor(wintypes.HWND(api.WindowFromPoint(point)), 2)
            if owner != target[0]:
                return False
        return json.dumps([target, focus_id()]) == expected and target == foreground()
    except Exception:
        return False
