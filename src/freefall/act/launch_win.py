"""`open "Name"` for the Windows CLI: a link, a known folder or an app.

Windows itself opens it, so a model does not have to press Win, type a name
and press Return. Links go to their default app. Apps come from the Start
menu list (shell:AppsFolder), which holds desktop and Store apps alike. A
file path never matches, and an uninstaller or Freefall itself is never opened.
"""

from __future__ import annotations

import os
import re
import time
from contextlib import contextmanager
from typing import Callable, Iterator

from ..open_links import SCHEME, link_error

NOT_FOUND = "open_not_found: no app or folder by that name"
NOT_IN_FRONT = "open_not_in_front: it did not come to the front, so keys could reach another window"
IN_FRONT_S = 10.0  # a cold start on a slow disk takes seconds
# Shell names, not paths: they are the same in every display language and
# follow folders the user or OneDrive moved.
FOLDERS = {
    "downloads": "shell:Downloads",
    "documents": "shell:Personal",
    "desktop": "shell:Desktop",
    "pictures": "shell:My Pictures",
    "music": "shell:My Music",
    "videos": "shell:My Video",
    "home": "shell:Profile",
}

# An uninstaller, and Freefall itself (the safety gate denies starting it).
_NEVER = re.compile("uninstall|freefall", re.IGNORECASE)
_WINDOWS_ID = re.compile(r"microsoft\.(?:windows\.?)?(\w+)_\w+!.*|\{[0-9a-f-]+\}\\(\w+)\.exe")


@contextmanager
def _com() -> Iterator[None]:
    """COM for this worker thread: the shell needs it."""
    import pythoncom

    pythoncom.CoInitialize()
    try:
        yield
    finally:
        pythoncom.CoUninitialize()


def start_apps() -> list[tuple[str, str]]:
    """(name, AppsFolder id) of every Start menu app."""
    import win32com.client

    try:
        with _com():
            items = win32com.client.Dispatch("Shell.Application").NameSpace("shell:AppsFolder").Items()
            return [(item.Name, item.Path) for item in items if item.Name and item.Path]
    except Exception as exc:  # pywintypes.com_error is not an OSError
        raise OSError(f"open_failed: the Start menu apps could not be read ({exc})") from exc


def _start(target: str) -> None:
    with _com():
        os.startfile(target)  # type: ignore[attr-defined]  # Windows only


def _front() -> tuple[int, str]:
    """The foreground window and its title; (0, "") between two windows."""
    import win32gui

    hwnd = win32gui.GetForegroundWindow()
    return hwnd, win32gui.GetWindowText(hwnd) if hwnd else ""


def _wait_in_front(kind: str, name: str, before: tuple[int, str], stopped: Callable[[], bool]) -> None:
    """Return once what was opened is in front: Windows starts an app and
    returns before its window exists, and a `type` line may come next.
    In front is another window than `before`, or the same one when it is
    titled as the app ("Untitled - Notepad") or, for a link or a folder,
    retitled (a folder's title can be translated)."""
    titled = re.compile(rf"(?:^|[-–—] ){re.escape(name)}(?:$| [-–—])", re.IGNORECASE)
    end = time.monotonic() + IN_FRONT_S
    while True:
        if stopped():
            raise ValueError("stopped by kill switch")
        hwnd, title = _front()
        shown = titled.search(title.replace("\u200b", ""))  # "Microsoft\u200b Edge"
        if hwnd and (hwnd != before[0] or shown or (kind != "app" and title != before[1])):
            return
        if time.monotonic() >= end:
            raise ValueError(NOT_IN_FRONT)
        time.sleep(0.05)


def _windows_name(app_id: str) -> str | None:
    """The untranslated name of an app that comes with Windows, from its id:
    `Microsoft.WindowsNotepad_8wekyb3d8bbwe!App` and `{...}\\notepad.exe` are
    both `notepad`, also where the Start menu says `Editor`. None for other
    apps: their ids can name something else (a `cmd` script, say)."""
    m = _WINDOWS_ID.fullmatch(app_id.casefold())
    return m and (m[1] or m[2])


def find_app(name: str, apps: list[tuple[str, str]]) -> tuple[str, str] | None:
    """The app `name` means: its exact Start menu name, else the untranslated
    name of a Windows app, else the shortest name that holds it as whole
    words (`chrome` is Google Chrome). None when nothing matches."""
    want = name.strip().casefold().removesuffix(".exe").strip()
    if not want:
        return None
    apps = sorted(
        (a for a in apps if not _NEVER.search(f"{a[0]} {a[1]}")),
        key=lambda a: (len(a[0]), a),
    )
    words = re.compile(rf"(?<!\w){re.escape(want)}(?!\w)")
    tests: list[Callable[[tuple[str, str]], object]] = [
        lambda a: a[0].casefold() == want,
        lambda a: _windows_name(a[1]) == want,
        lambda a: words.search(a[0].casefold()),
    ]
    return next((a for test in tests for a in apps if test(a)), None)


def open_target(name: str, stopped: Callable[[], bool] = lambda: False) -> tuple[str, str]:
    """Open it, wait until it is in front and return (kind, name). Raises
    ValueError or OSError with the error the model reads. Nothing opens once
    `stopped()` is true."""
    text = name.strip()
    folder = re.sub(r" folder$", "", text, flags=re.IGNORECASE)
    if SCHEME.match(text):
        if error := link_error(text):
            raise ValueError(error)
        kind, target = "url", text
    elif target := FOLDERS.get(folder.casefold(), ""):
        kind, text = "folder", folder
    else:
        app = find_app(text, start_apps())
        if app is None:
            raise ValueError(NOT_FOUND)
        kind, text, target = "app", app[0], f"shell:AppsFolder\\{app[1]}"
    if stopped():
        raise ValueError("stopped by kill switch")
    before = _front()
    _start(target)
    _wait_in_front(kind, text, before, stopped)
    return kind, text
