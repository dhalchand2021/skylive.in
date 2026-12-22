"""Trusting the agent CLIs on Windows, and the tunnel agents that use MCP.

Windows has no `getuid` and no mode bits: a CLI is trusted when its file and
its folder are owned by this user or the machine and only trusted accounts may
write to them (`_win32.safe_owner`). These tests use a throwaway folder for the
files and only read the real ones (System32) where Windows is present, so
nothing is installed and no CLI is ever run.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from freefall import accounts, _win32
from freefall.providers import chatgpt

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows file owners and ACLs")


@pytest.fixture
def windows(monkeypatch):
    """The Windows branches of `chatgpt`, on any OS (owners cannot be read here)."""
    monkeypatch.setattr(chatgpt.sys, "platform", "win32")
    return chatgpt


def write(path: Path, text: str = "@echo off\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_windows_looks_for_the_shim_names_a_cli_is_installed_as(windows, tmp_path):
    assert windows._names("codex") == ("codex.exe", "codex.cmd", "codex.bat", "codex.com")
    assert windows._is_executable(write(tmp_path / "codex.cmd"))
    assert not windows._is_executable(write(tmp_path / "codex.js"))
    assert not windows._is_executable(tmp_path / "missing.cmd")


def test_windows_runs_a_cmd_shim_through_cmd_exe(windows, tmp_path, monkeypatch):
    shim = write(tmp_path / "npm" / "codex.cmd")
    monkeypatch.setenv("COMSPEC", r"C:\WINDOWS\system32\cmd.exe")
    argv = windows.argv_for([str(shim), "login", "status"])
    assert argv[0] == r"C:\WINDOWS\system32\cmd.exe"
    assert argv[1:3] == ["/d", "/s"]
    assert argv[3] == "/c"
    # cmd's own quoting: the program and each argument go on one line.
    assert str(shim) in argv[4] and "login" in argv[4]
    # A real executable runs as itself, never through a shell.
    real = tmp_path / "codex.exe"
    assert windows.argv_for([str(real), "login"]) == [str(real), "login"]


def test_windows_keeps_the_environment_a_child_needs_and_no_key(windows):
    env = {
        "SystemRoot": r"C:\WINDOWS",
        "USERPROFILE": r"C:\Users\someone",
        "LOCALAPPDATA": r"C:\Users\someone\AppData\Local",
        "PATHEXT": ".COM;.EXE;.BAT;.CMD",
        "OPENAI_API_KEY": "sk-secret-value",
        "ANTHROPIC_API_KEY": "sk-ant-secret-value",
    }
    child = windows.child_env(r"C:\Users\someone\AppData\Roaming\npm\codex.cmd", env, Path(r"C:\Users\someone"))
    assert child["SystemRoot"] and child["USERPROFILE"] and child["PATHEXT"]
    assert "sk-secret-value" not in repr(child) and "sk-ant-secret-value" not in repr(child)
    # PATH is rebuilt from the CLI's own folders and Windows' own: no key path in it.
    assert all(Path(p).is_absolute() for p in child["PATH"].split(";") if p)


@windows_only
def test_only_this_user_and_the_machine_may_replace_a_cli(tmp_path):
    me = _win32.current_user_sid()
    assert me and me.startswith("S-1-5-21-")
    folder = tmp_path / "tools"
    exe = write(folder / "codex.cmd")
    # The user's own folder and Windows' own files are trusted.
    assert _win32.safe_owner(folder)
    assert _win32.safe_owner(Path(r"C:\WINDOWS\System32\cmd.exe"))
    assert chatgpt.trusted_executable(exe) == str(exe)
    # A file with another extension is not runnable, so it is never trusted.
    assert chatgpt.trusted_executable(write(folder / "codex.js")) is None
    # Discovery finds the shim in a folder it is given, and nothing else there.
    assert chatgpt.find_in_dirs("codex", env={"PATH": str(folder)}, home=tmp_path) == str(exe)
    assert chatgpt.find_in_dirs("claude", env={"PATH": str(folder)}, home=tmp_path) is None
    # A relative or current-folder PATH entry is never searched.
    assert chatgpt.find_in_dirs("codex", env={"PATH": "."}, home=tmp_path) is None


@windows_only
def test_a_trusted_cli_is_found_and_an_opened_folder_is_refused(tmp_path, monkeypatch):
    exe = write(tmp_path / "bin" / "codex.cmd")
    monkeypatch.delenv("FREEFALL_CODEX_BIN", raising=False)
    monkeypatch.setattr(chatgpt, "_candidate_dirs", lambda home: [])
    env = {"PATH": str(exe.parent)}
    assert chatgpt.find_codex(None, env=env, home=tmp_path) == str(exe)
    # Everyone may add files to the folder: anything there could be swapped for
    # something else between the check and the run, so nothing in it is used.
    grant = subprocess.run(
        ["icacls", str(exe.parent), "/grant", "*S-1-1-0:(OI)(CI)M"],
        capture_output=True,
        text=True,
    )
    if grant.returncode != 0:
        pytest.skip(f"icacls could not open the folder: {grant.stderr.strip()}")
    try:
        assert _win32.safe_owner(exe.parent) is False
        assert chatgpt.trusted_executable(exe) is None
        assert chatgpt.find_codex(None, env=env, home=tmp_path) is None
        assert accounts.find(accounts.CLIS[0], env=env, home=tmp_path) is None
    finally:
        subprocess.run(["icacls", str(exe.parent), "/remove:g", "*S-1-1-0"], capture_output=True)


def test_the_mcp_tunnel_agents_and_their_checks():
    ids = [a.id for a in accounts.MCP_AGENTS]
    assert ids == ["freemilk", "hark"]
    assert all(a.tunnel == "cloudflared" for a in accounts.MCP_AGENTS)
    assert {a.name for a in accounts.MCP_AGENTS} == {"FreeMilk", "Hark Pro"}
    token = "a" * 40
    assert accounts.tunnel_issue("wss://abc.trycloudflare.com", token) is None
    assert accounts.tunnel_issue("https://host.example/mcp", token) is None
    assert accounts.tunnel_issue("ws://127.0.0.1:8766/mcp", token) is None
    assert "wss://" in accounts.tunnel_issue("ws://host.example", token)
    assert "credential" in accounts.tunnel_issue("wss://user:pw@host.example", token)
    assert "hex" in accounts.tunnel_issue("wss://host.example", "sk-1234")
    assert "hex" in accounts.tunnel_issue("wss://host.example", "a" * 31)
    # The reason never echoes the token.
    assert "sk-secret-value" not in accounts.tunnel_issue("wss://host.example", "sk-secret-value")
