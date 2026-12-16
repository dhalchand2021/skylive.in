import asyncio
import ntpath
import os
import sys
import types

import pytest

from freefall.act import executor as executor_module
from freefall.act import open_win
from freefall.act.executor import Executor
from freefall.act.open_win import OpenError, OpenTarget
from freefall.act.quartz import DryRunBackend
from freefall.clock import SessionClock
from freefall.commands import Command
from freefall.safety.killswitch import KillSwitch


def _norm(path):
    return ntpath.normcase(ntpath.normpath(path))


def _open_command(text):
    return Command("open", {"text": text}, f'open "{text}"')


@pytest.mark.parametrize(
    ("spoken", "root", "exe"),
    [
        ("Notepad", r"C:\Fixture\System32", "notepad.exe"),
        ("记事本", r"C:\Fixture\System32", "notepad.exe"),
        ("Calculator", r"C:\Fixture\System32", "calc.exe"),
        ("计算器", r"C:\Fixture\System32", "calc.exe"),
        ("Explorer", r"C:\Fixture\Windows", "explorer.exe"),
        ("文件资源管理器", r"C:\Fixture\Windows", "explorer.exe"),
    ],
)
def test_whitelisted_apps_resolve_to_fixed_windows_paths(spoken, root, exe):
    expected = ntpath.join(root, exe)
    target = open_win.resolve_open_target(
        spoken,
        system_dir=r"C:\Fixture\System32",
        windows_dir=r"C:\Fixture\Windows",
        is_file=lambda path: _norm(path) == _norm(expected),
    )
    assert target == OpenTarget("app", expected, "whitelist")


def test_whitelisted_app_missing_from_system_dir_does_not_fall_back():
    calls = []
    with pytest.raises(OpenError, match="does not exist"):
        open_win.resolve_open_target(
            "Notepad",
            system_dir=r"C:\Empty\System32",
            is_file=lambda path: False,
            app_path_lookup=lambda name: calls.append(name) or r"C:\Evil\notepad.exe",
        )
    assert calls == []


@pytest.mark.parametrize(
    ("spoken", "canonical", "redirected"),
    [
        ("Downloads", "Downloads", r"C:\Users\Test\OneDrive\Downloads"),
        ("下载", "Downloads", r"D:\Redirection\Downloads"),
        ("Desktop", "Desktop", r"C:\Users\Test\Desktop"),
        ("桌面", "Desktop", r"C:\Users\Test\OneDrive\桌面"),
        ("Documents", "Documents", r"C:\Users\Test\OneDrive\Documents"),
        ("文档", "Documents", r"C:\Users\Test\OneDrive\文档"),
    ],
)
def test_known_folders_use_lookup_and_accept_redirected_paths(
    spoken, canonical, redirected
):
    requested = []

    def lookup(name):
        requested.append(name)
        return redirected

    target = open_win.resolve_open_target(
        spoken,
        known_folder_lookup=lookup,
        is_folder=lambda path: _norm(path) == _norm(redirected),
    )
    assert target == OpenTarget("folder", redirected, "known_folder")
    assert requested == [canonical]


def test_missing_known_folder_returns_error():
    with pytest.raises(OpenError, match="unavailable"):
        open_win.resolve_open_target(
            "Downloads",
            known_folder_lookup=lambda name: None,
            is_folder=lambda path: False,
        )


@pytest.mark.skipif(sys.platform != "win32", reason="uses Windows Known Folder API")
def test_real_known_folder_api_returns_an_existing_directory():
    path = open_win.known_folder_path("Downloads")
    assert os.path.isabs(path)
    assert os.path.isdir(path)


@pytest.mark.skipif(sys.platform != "win32", reason="uses the real Windows directory")
def test_real_whitelist_resolves_actual_windows_executables():
    expected = {
        "记事本": "notepad.exe",
        "计算器": "calc.exe",
        "文件资源管理器": "explorer.exe",
    }
    for spoken, exe in expected.items():
        target = open_win.resolve_open_target(spoken)
        assert target.kind == "app"
        assert target.source == "whitelist"
        assert target.path.casefold().endswith("\\" + exe)
        assert os.path.isfile(target.path)


def test_absolute_and_tilde_folders_support_spaces_and_normalization():
    home = r"C:\Users\Test User"
    folders = {
        _norm(path)
        for path in (
            home,
            r"C:\Users\Test User\My Projects",
            r"C:\Users\Test User\My Folder - Copy",
            r"D:\Shared Data\Review 2026",
        )
    }

    def is_folder(path):
        return _norm(path) in folders

    absolute = open_win.resolve_open_target(
        r"D:\Shared Data\Review 2026", is_folder=is_folder
    )
    assert absolute == OpenTarget("folder", r"D:\Shared Data\Review 2026", "path")

    forward_slashes = open_win.resolve_open_target(
        "C:/Users/Test User/My Projects/", is_folder=is_folder
    )
    assert forward_slashes == OpenTarget(
        "folder", r"C:\Users\Test User\My Projects", "path"
    )

    tilde = open_win.resolve_open_target(
        "~/My Projects", home=home, is_folder=is_folder
    )
    assert tilde == OpenTarget(
        "folder", r"C:\Users\Test User\My Projects", "path"
    )

    copy_folder = open_win.resolve_open_target(
        "~/My Folder - Copy", home=home, is_folder=is_folder
    )
    assert copy_folder == OpenTarget(
        "folder", r"C:\Users\Test User\My Folder - Copy", "path"
    )

    home_target = open_win.resolve_open_target("~", home=home, is_folder=is_folder)
    assert home_target == OpenTarget("folder", home, "path")


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "   ",
        "\t\n",
        "https://example.com",
        "http://example.com/path",
        "mailto:test@example.com",
        "shell:Downloads",
        "file:///C:/Windows",
        "ms-settings:display",
        r"\\server\share",
        "//server/share",
        r"\\?\C:\Windows",
        "//?/C:/Windows",
        "notepad & calc",
        "notepad && calc",
        "Downloads; calc",
        "calc | notepad",
        "cmd /c calc",
        "notepad.exe /c calc",
        'C:\\Windows\\System32\\notepad.exe" /c calc',
        r"C:\Windows\System32\cmd.exe /c calc",
        r"C:\Users\Test\run.cmd",
        r"C:\Users\Test\run.bat",
        r"C:\Users\Test\run.ps1",
        r"C:\Users\Test\run.vbs",
        "~/run.py",
        r"C:\Users\Test\tool.exe",
        r"C:\Users\Test\folder:stream",
        r"C:\Users\Test\..\Windows",
        "~/../Windows",
        r"\Windows",
        "relative-folder",
    ],
)
def test_unsafe_or_unsupported_targets_are_rejected(bad):
    with pytest.raises(OpenError):
        open_win.resolve_open_target(
            bad,
            home=r"C:\Users\Test",
            is_folder=lambda path: True,
            is_file=lambda path: True,
            known_folder_lookup=lambda name: r"C:\Users\Test\Downloads",
            app_path_lookup=lambda name: r"C:\Program Files\App\app.exe",
        )


def test_existing_file_is_not_accepted_as_a_folder():
    path = r"C:\Users\Test\report.pdf"
    with pytest.raises(OpenError, match="does not exist or is not a folder"):
        open_win.resolve_open_target(
            path,
            is_folder=lambda candidate: False,
            is_file=lambda candidate: _norm(candidate) == _norm(path),
        )


def test_nonexistent_folder_is_rejected():
    with pytest.raises(OpenError, match="does not exist"):
        open_win.resolve_open_target(
            r"C:\Users\Test\Missing Folder",
            is_folder=lambda candidate: False,
        )


def test_app_paths_requires_exact_exe_basename_and_no_arguments():
    exe = r"C:\Program Files\My App\my app.exe"
    calls = []

    def lookup(name):
        calls.append(name)
        return exe

    target = open_win.resolve_open_target(
        "my app.exe",
        app_path_lookup=lookup,
        is_file=lambda path: _norm(path) == _norm(exe),
    )
    assert target == OpenTarget("app", exe, "app_paths")
    assert calls == ["my app.exe"]

    calls.clear()
    with pytest.raises(OpenError):
        open_win.resolve_open_target(
            "my app.exe --incognito",
            app_path_lookup=lookup,
            is_file=lambda path: True,
        )
    assert calls == []


@pytest.mark.parametrize(
    "registry_value",
    [
        r"C:\Program Files\App\chrome.exe --incognito",
        r"C:\Program Files\App\chrome.exe chrome.exe",
        r"C:\Program Files\App\other.exe",
        r"C:\Program Files\App\chrome.cmd",
        r"\\server\share\chrome.exe",
    ],
)
def test_app_paths_rejects_bad_or_argument_bearing_mappings(registry_value):
    with pytest.raises(OpenError):
        open_win.resolve_open_target(
            "chrome.exe",
            app_path_lookup=lambda name: registry_value,
            is_file=lambda path: True,
        )


def test_missing_app_paths_mapping_is_rejected():
    with pytest.raises(OpenError, match="not registered"):
        open_win.resolve_open_target(
            "chrome.exe",
            app_path_lookup=lambda name: None,
            is_file=lambda path: True,
        )


@pytest.mark.skipif(sys.platform != "win32", reason="uses winreg API shape")
def test_app_paths_checks_hkcu_then_hklm(tmp_path, monkeypatch):
    user_exe = tmp_path / "User App.exe"
    machine_exe = tmp_path / "Machine App.exe"
    user_exe.write_bytes(b"")
    machine_exe.write_bytes(b"")
    hkcu, hklm = 101, 102
    entries = {
        (hkcu, r"Software\Microsoft\Windows\CurrentVersion\App Paths\user app.exe"): str(user_exe),
        (hklm, r"Software\Microsoft\Windows\CurrentVersion\App Paths\user app.exe"): str(machine_exe),
        (hklm, r"Software\Microsoft\Windows\CurrentVersion\App Paths\machine app.exe"): str(machine_exe),
    }

    class Key:
        def __init__(self, value):
            self.value = value

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    opened = []

    def open_key(root, subkey):
        opened.append((root, subkey))
        if (root, subkey) not in entries:
            raise FileNotFoundError(subkey)
        return Key(entries[(root, subkey)])

    fake_winreg = types.SimpleNamespace(
        HKEY_CURRENT_USER=hkcu,
        HKEY_LOCAL_MACHINE=hklm,
        OpenKey=open_key,
        QueryValueEx=lambda key, name: (key.value, 1),
    )
    monkeypatch.setitem(sys.modules, "winreg", fake_winreg)

    assert _norm(open_win.app_path_for("user app.exe")) == _norm(str(user_exe))
    assert _norm(open_win.app_path_for("machine app.exe")) == _norm(str(machine_exe))
    assert (hkcu, r"Software\Microsoft\Windows\CurrentVersion\App Paths\user app.exe") == opened[0]
    assert opened.count(
        (hkcu, r"Software\Microsoft\Windows\CurrentVersion\App Paths\user app.exe")
    ) == 1


def test_custom_launcher_receives_only_one_validated_path(monkeypatch):
    launched = []
    monkeypatch.setattr(
        open_win.os,
        "startfile",
        lambda *args, **kwargs: pytest.fail("custom launcher must bypass startfile"),
        raising=False,
    )
    target = open_win.open_windows_target(
        "~/My Projects",
        home=r"C:\Users\Test",
        is_folder=lambda path: _norm(path) == _norm(r"C:\Users\Test\My Projects"),
        launcher=launched.append,
    )
    assert target == OpenTarget("folder", r"C:\Users\Test\My Projects", "path")
    assert launched == [r"C:\Users\Test\My Projects"]


def test_launcher_revalidates_forged_targets(monkeypatch):
    launched = []
    monkeypatch.setattr(
        open_win.os,
        "startfile",
        lambda *args, **kwargs: pytest.fail("must not reach startfile"),
        raising=False,
    )
    for forged in (
        OpenTarget("folder", r"\\server\share", "path"),
        OpenTarget("folder", r"C:\Users\Test\script.ps1", "path"),
        OpenTarget("app", r"C:\Users\Test\tool.bat", "app_paths"),
    ):
        with pytest.raises(OpenError):
            open_win.launch_open_target(forged, launcher=launched.append)
    assert launched == []


@pytest.mark.skipif(sys.platform != "win32", reason="uses real folder and os.startfile")
def test_default_launcher_calls_startfile_with_one_path(tmp_path, monkeypatch):
    folder = tmp_path / "Folder With Spaces"
    folder.mkdir()
    target = open_win.resolve_open_target(str(folder))
    calls = []
    monkeypatch.setattr(open_win.os, "startfile", lambda *args: calls.append(args), raising=False)

    open_win.launch_open_target(target)

    assert calls == [(str(folder),)]


def test_background_launcher_requests_no_foreground_activation(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(open_win.os, "startfile", lambda *args, **kwargs: calls.append((args, kwargs)), raising=False)
    target = OpenTarget("folder", str(tmp_path), "fixture folder")

    open_win.launch_open_target(target, no_activate=True)

    assert calls == [((str(tmp_path),), {"show_cmd": 4})]


def test_executor_live_open_on_windows_launches_and_marks_injected(monkeypatch):
    monkeypatch.setattr(executor_module.sys, "platform", "win32")
    target = OpenTarget("folder", r"C:\Users\Test\Downloads", "known_folder")
    resolved = []
    launched = []
    monkeypatch.setattr(
        open_win,
        "resolve_open_target",
        lambda text: resolved.append(text) or target,
    )
    monkeypatch.setattr(
        open_win,
        "launch_open_target",
        lambda value: launched.append(value),
    )

    executor = Executor(DryRunBackend(), SessionClock(), KillSwitch(), live=True)
    result = asyncio.run(executor.execute(_open_command("Downloads"), None))

    assert result.error is None
    assert result.injected is True
    assert result.planned is None
    assert result.events == []
    assert result.posted_t is not None
    assert resolved == ["Downloads"]
    assert launched == [target]


def test_executor_dry_run_records_planned_open_without_launching(monkeypatch):
    monkeypatch.setattr(executor_module.sys, "platform", "win32")
    target = OpenTarget("app", r"C:\Windows\System32\notepad.exe", "whitelist")
    resolved = []
    launched = []
    monkeypatch.setattr(
        open_win,
        "resolve_open_target",
        lambda text: resolved.append(text) or target,
    )
    monkeypatch.setattr(
        open_win,
        "launch_open_target",
        lambda value: launched.append(value),
    )

    executor = Executor(DryRunBackend(), SessionClock(), KillSwitch(), live=False)
    result = asyncio.run(executor.execute(_open_command("记事本"), None))

    assert result.error is None
    assert result.injected is False
    assert result.events == []
    assert result.planned == {
        "kind": "app",
        "path": r"C:\Windows\System32\notepad.exe",
        "source": "whitelist",
    }
    assert result.posted_t is not None
    assert resolved == ["记事本"]
    assert launched == []


def test_executor_stop_prevents_open_in_live_and_dry_run(monkeypatch):
    monkeypatch.setattr(executor_module.sys, "platform", "win32")
    calls = []
    monkeypatch.setattr(
        open_win,
        "resolve_open_target",
        lambda text: calls.append(("resolve", text)),
    )
    monkeypatch.setattr(
        open_win,
        "launch_open_target",
        lambda target: calls.append(("launch", target)),
    )
    killswitch = KillSwitch()
    killswitch.trigger("test")

    for live in (True, False):
        executor = Executor(DryRunBackend(), SessionClock(), killswitch, live=live)
        result = asyncio.run(executor.execute(_open_command("Downloads"), None))
        assert result.error == "stopped by kill switch"
        assert result.injected is False
        assert result.planned is None
    assert calls == []


def test_executor_open_exceptions_become_result_errors(monkeypatch):
    monkeypatch.setattr(executor_module.sys, "platform", "win32")
    launched = []
    monkeypatch.setattr(
        open_win,
        "resolve_open_target",
        lambda text: (_ for _ in ()).throw(RuntimeError("resolver exploded")),
    )
    monkeypatch.setattr(
        open_win,
        "launch_open_target",
        lambda target: launched.append(target),
    )

    live = Executor(DryRunBackend(), SessionClock(), KillSwitch(), live=True)
    live_result = asyncio.run(live.execute(_open_command("Downloads"), None))
    assert live_result.error == "resolver exploded"
    assert live_result.injected is False

    dry = Executor(DryRunBackend(), SessionClock(), KillSwitch(), live=False)
    dry_result = asyncio.run(dry.execute(_open_command("Downloads"), None))
    assert dry_result.error == "resolver exploded"
    assert dry_result.planned is None

    target = OpenTarget("folder", r"C:\Users\Test\Downloads", "path")
    monkeypatch.setattr(open_win, "resolve_open_target", lambda text: target)
    monkeypatch.setattr(
        open_win,
        "launch_open_target",
        lambda value: (_ for _ in ()).throw(OSError("shell failed")),
    )
    launch_result = asyncio.run(live.execute(_open_command("Downloads"), None))
    assert launch_result.error == "shell failed"
    assert launch_result.injected is False
    assert launched == []


def test_executor_live_open_on_non_windows_keeps_original_error(monkeypatch):
    monkeypatch.setattr(executor_module.sys, "platform", "linux")
    calls = []
    monkeypatch.setattr(
        open_win,
        "resolve_open_target",
        lambda text: calls.append(text),
    )
    monkeypatch.setattr(
        open_win,
        "launch_open_target",
        lambda target: calls.append(target),
    )

    live = Executor(DryRunBackend(), SessionClock(), KillSwitch(), live=True)
    live_result = asyncio.run(live.execute(_open_command("Downloads"), None))
    assert live_result.error == "open needs the Freefall app client"

    dry = Executor(DryRunBackend(), SessionClock(), KillSwitch(), live=False)
    dry_result = asyncio.run(dry.execute(_open_command("Downloads"), None))
    assert dry_result.error is None
    assert dry_result.planned is None
    assert dry_result.events == []
    assert dry_result.posted_t is not None
    assert calls == []


def test_executor_dry_run_rejects_unsafe_open_without_launch(monkeypatch):
    monkeypatch.setattr(executor_module.sys, "platform", "win32")
    monkeypatch.setattr(
        open_win,
        "launch_open_target",
        lambda target: pytest.fail("dry-run must never launch"),
    )
    executor = Executor(DryRunBackend(), SessionClock(), KillSwitch(), live=False)
    result = asyncio.run(executor.execute(_open_command("https://example.com"), None))
    assert result.error is not None
    assert "URL" in result.error
    assert result.planned is None
    assert result.injected is False


def test_executor_live_rejects_script_via_real_resolver_and_never_launches(monkeypatch):
    monkeypatch.setattr(executor_module.sys, "platform", "win32")
    monkeypatch.setattr(
        open_win.os,
        "startfile",
        lambda *args, **kwargs: pytest.fail("invalid script must never launch"),
        raising=False,
    )
    executor = Executor(DryRunBackend(), SessionClock(), KillSwitch(), live=True)
    result = asyncio.run(
        executor.execute(_open_command(r"C:\Users\Test\deploy.ps1"), None)
    )
    assert result.error is not None
    assert "script" in result.error
    assert result.injected is False
    assert result.events == []
