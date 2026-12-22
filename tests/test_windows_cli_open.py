"""`open "Name"` in the Windows CLI (act/launch_win.py). It used to fail with
"open needs the Freefall app client". Nothing is opened here and this
machine's Start menu and windows are not read: the calls to Windows are
replaced."""

import asyncio
import sys

import pytest

from freefall.act import launch_win
from freefall.act.executor import Executor
from freefall.act.launch_win import FOLDERS, NOT_FOUND, NOT_IN_FRONT, find_app, open_target
from freefall.act.quartz import DryRunBackend
from freefall.brain.prompt import system_prompt
from freefall.clock import SessionClock
from freefall.commands import parse_line
from freefall.open_links import REFUSED
from freefall.safety.killswitch import KillSwitch

SYSTEM32 = "{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}"
ENGLISH_11 = [
    ("Google Chrome Canary", "ChromeCanary"),
    ("Google Chrome", "Chrome"),
    ("Microsoft Edge", "MSEdge"),
    ("Notepad", "Microsoft.WindowsNotepad_8wekyb3d8bbwe!App"),
    ("Calculator", "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"),
    ("Visual Studio Code", "Microsoft.VisualStudioCode"),
    ("C++ Builder", "Builder"),
    # Real ids that are not Windows app names: neither is `cmd`, `15` or `base`.
    ("Freefall", r"D:\Programs\Freefall\freefall.cmd"),
    ("Command Prompt", SYSTEM32 + r"\cmd.exe"),
    ("Word", "Microsoft.Office.WINWORD.EXE.15"),
    ("Spyder", "anaconda.Spyder.anaconda3.base"),
    ("Uninstall Foo", r"C:\Program Files\Foo\remove.exe"),
    ("Remove Bar", r"C:\Program Files\Bar\uninstall.exe"),
]
GERMAN_10 = [
    ("Editor", SYSTEM32 + r"\notepad.exe"),
    ("Rechner", "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"),
    ("Eingabeaufforderung", SYSTEM32 + r"\cmd.exe"),
]


@pytest.fixture
def started(monkeypatch):
    calls = []
    monkeypatch.setattr(launch_win, "start_apps", lambda: ENGLISH_11)
    monkeypatch.setattr(launch_win, "_start", calls.append)
    monkeypatch.setattr(launch_win, "_front", lambda: (2 if calls else 1, "a window"))
    return calls


@pytest.mark.parametrize(
    "apps, name, found",
    [
        (ENGLISH_11, "NOTEPAD", "Notepad"),
        (ENGLISH_11, "notepad.exe", "Notepad"),
        (ENGLISH_11, "chrome", "Google Chrome"),
        (ENGLISH_11, "edge", "Microsoft Edge"),
        (ENGLISH_11, "visual studio", "Visual Studio Code"),
        (ENGLISH_11, "c++", "C++ Builder"),
        (ENGLISH_11, "cmd", "Command Prompt"),
        (ENGLISH_11, "15", None),
        (ENGLISH_11, "base", None),
        (ENGLISH_11, "note", None),  # part of a word is not a name
        (ENGLISH_11, "notpad", None),  # no guess from a misspelling
        (ENGLISH_11, " ", None),
        # An uninstaller never opens, by its name or its file.
        (ENGLISH_11, "Uninstall Foo", None),
        (ENGLISH_11, "Remove Bar", None),
        (ENGLISH_11, "Freefall", None),  # the safety gate denies starting itself, too
        # The Start menu is translated; the ids are not.
        (GERMAN_10, "Editor", "Editor"),
        (GERMAN_10, "Notepad", "Editor"),
        (GERMAN_10, "calculator", "Rechner"),
        (GERMAN_10, "cmd", "Eingabeaufforderung"),
    ],
)
def test_find_app(apps, name, found):
    assert (find_app(name, apps) or (None,))[0] == found


@pytest.mark.parametrize(
    "name, result, target",
    [
        ("chrome", ("app", "Google Chrome"), "shell:AppsFolder\\Chrome"),
        ("Downloads", ("folder", "Downloads"), "shell:Downloads"),
        ("documents folder", ("folder", "documents"), "shell:Personal"),
        ("https://example.com/a", ("url", "https://example.com/a"), "https://example.com/a"),
    ],
)
def test_open_target(started, name, result, target):
    assert open_target(name) == result
    assert started == [target]


@pytest.mark.parametrize(
    "name, error",
    [
        ("spotify", NOT_FOUND),
        ("file:///C:/x.exe", REFUSED),
        (r"C:\Windows\regedit.exe", REFUSED),
        (r"\\server\share", NOT_FOUND),
        (r"..\run.exe", NOT_FOUND),
    ],
)
def test_nothing_else_opens(started, name, error):
    with pytest.raises(ValueError) as refused:
        open_target(name)
    assert str(refused.value) == error and started == []


def test_a_stop_while_the_start_menu_is_read_opens_nothing(started):
    with pytest.raises(ValueError, match="stopped"):
        open_target("chrome", stopped=lambda: True)
    assert started == []


TERMINAL = (1, 'freefall run --text "open Notepad"')


@pytest.mark.parametrize(
    "name, fronts, in_front",
    [
        # The window comes up a moment later, with no window in front between.
        ("Notepad", [TERMINAL, TERMINAL, (0, ""), (2, "Untitled - Notepad")], True),
        ("Notepad", [TERMINAL], False),  # opened behind: its name in another title is not enough
        ("Notepad", [(1, "a.txt - Notepad")], True),  # already in front
        ("Downloads", [(1, "Downloads - File Explorer")], True),
        # The same window retitled: a translated folder name, and the user's name for Home.
        ("Documents", [(1, "Dieser PC"), (1, "Dokumente")], True),
        ("Home", [(1, "This PC"), (1, "Sam")], True),
        ("Edge", [(1, "Mail - Personal - Microsoft\u200b Edge")], True),  # its real title has a zero-width space
        ("https://example.com", [(1, "Mail - Chrome"), (1, "Example Domain - Chrome")], True),
        ("https://example.com", [(1, "Mail - Chrome")], False),
    ],
)
def test_open_returns_only_when_it_is_in_front(started, monkeypatch, name, fronts, in_front):
    """Else a `type` line right after it goes to the window that was in front."""
    left = list(fronts)
    monkeypatch.setattr(launch_win, "_front", lambda: left.pop(0) if len(left) > 1 else left[0])
    monkeypatch.setattr(launch_win, "IN_FRONT_S", 0.3)
    if in_front:
        open_target(name)
        assert len(left) == 1  # it waited for the last one
    else:
        with pytest.raises(ValueError) as refused:
            open_target(name)
        assert str(refused.value) == NOT_IN_FRONT
    assert len(started) == 1


@pytest.mark.parametrize("spelling", ["{}", "{} folder", "{} Folder"])
@pytest.mark.parametrize("folder", FOLDERS)
def test_a_folder_shown_in_the_same_window_is_in_front(started, monkeypatch, folder, spelling):
    """Explorer may keep its window and only retitle it."""
    titles = ["This PC - File Explorer", f"{folder.title()} - File Explorer"]
    monkeypatch.setattr(launch_win, "IN_FRONT_S", 0)
    monkeypatch.setattr(launch_win, "_front", lambda: (1, titles[len(started)]))
    assert open_target(spelling.format(folder)) == ("folder", folder)
    started.clear()
    titles[1] = titles[0]  # the title did not change: not shown
    with pytest.raises(ValueError) as refused:
        open_target(spelling.format(folder))
    assert str(refused.value) == NOT_IN_FRONT


def test_a_stop_while_it_waits_ends_the_wait(started, monkeypatch):
    monkeypatch.setattr(launch_win, "_front", lambda: TERMINAL)
    with pytest.raises(ValueError, match="stopped"):
        open_target("chrome", stopped=lambda: bool(started))


def test_an_install_without_pywin32_says_so(monkeypatch):
    def missing():
        raise ModuleNotFoundError("No module named 'win32gui'")

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(launch_win, "_front", missing)
    ex = Executor(DryRunBackend(), SessionClock(), KillSwitch(), live=True)
    res = asyncio.run(ex.execute(parse_line('open "Downloads"'), None))
    assert "win32gui" in res.error


def test_the_prompt_offers_open_only_where_it_works():
    windows = system_prompt("norm1000", platform="windows")
    cli = system_prompt("norm1000", platform="windows", can_open=True)
    assert 'open "Name"' not in windows and "Press win to open Start" in windows
    assert 'open "Name"' in cli and "Press win to open Start" not in cli
    mac = system_prompt("norm1000", platform="macos")
    assert system_prompt("norm1000", platform="macos", can_open=True) == mac


def test_a_live_open_line_runs_on_windows_only(started, monkeypatch):
    def run(line, live=True, stopped=False):
        ex = Executor(DryRunBackend(), SessionClock(), KillSwitch(), live=live)
        if stopped:
            ex.killswitch.trigger("Esc twice")
        return asyncio.run(ex.execute(parse_line(line), None))

    # The launcher is faked, so both branches run on every platform.
    monkeypatch.setattr(sys, "platform", "linux")
    assert run('open "chrome"').error == "open needs the Freefall app client"
    monkeypatch.setattr(sys, "platform", "win32")
    assert run('open "chrome"', live=False).error is None  # dry run
    assert run('open "spotify"').error == NOT_FOUND
    assert run('open "chrome"', stopped=True).error == "stopped by kill switch"
    assert started == []
    res = run('open "chrome"')
    assert (res.error, res.injected, res.opened_kind, res.opened_app) == (None, True, "app", "Google Chrome")
    assert started == ["shell:AppsFolder\\Chrome"]
