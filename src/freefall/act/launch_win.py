"""`open "Name"` for the Windows CLI: a link, a known folder or an app.

Windows itself opens it, so a model does not have to press Win, type a name
and press Return. Links go to their default app. Apps come from the Start
menu list (shell:AppsFolder), which holds desktop and Store apps alike. A
file path never matches, and an uninstaller is never opened.
"""

from __future__ import annotations

import os
import re
from contextlib import contextmanager
from typing import Callable, Iterator

from ..open_links import SCHEME, link_error

NOT_FOUND = "open_not_found: no app or folder by that name"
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
        (a for a in apps if "uninstall" not in f"{a[0]} {a[1]}".casefold()),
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
    """Open it and return (kind, name). Raises ValueError or OSError with the
    error the model reads; nothing opens then, nor once `stopped()` is true."""
    text = name.strip()
    if SCHEME.match(text):
        if error := link_error(text):
            raise ValueError(error)
        kind, target = "url", text
    elif folder := FOLDERS.get(text.casefold().removesuffix(" folder")):
        kind, target = "folder", folder
    else:
        app = find_app(text, start_apps())
        if app is None:
            raise ValueError(NOT_FOUND)
        kind, text, target = "app", app[0], f"shell:AppsFolder\\{app[1]}"
    if stopped():
        raise ValueError("stopped by kill switch")
    _start(target)
    return kind, text
