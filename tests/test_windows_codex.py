"""Offline Windows plan selection and Codex app-server tests. No account or model required."""

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from freefall.providers import chatgpt, windows_codex
from freefall.providers.base import Message, ProviderError

STUB = Path(__file__).with_name("codex_stub.py")


def test_discovery_ignores_relative_paths_and_never_falls_back_from_explicit(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    home = tmp_path / "empty"
    install = tmp_path / "trusted"
    expected = install / "codex.exe"
    choices = list(windows_codex.candidates(home, os.pathsep.join(["", ".", "relative", str(tmp_path), str(install)])))
    assert expected in choices
    assert all(p.is_absolute() and p.parent != tmp_path for p in choices)
    monkeypatch.setattr(windows_codex, "trusted", lambda p: p == expected)
    assert windows_codex.find("", home, str(install)) == str(expected)
    assert windows_codex.find("untrusted.exe", home, str(install)) is None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows signature and ACL validation")
def test_unsigned_files_and_wrappers_are_never_executed(tmp_path):
    for name in ("codex.cmd", "codex.ps1", "codex.exe"):
        path = tmp_path / name
        path.write_bytes(b"not a signed executable")
        assert not windows_codex.trusted(path)


def test_codex_child_environment_drops_api_keys_and_owner_token(tmp_path, monkeypatch):
    monkeypatch.setattr(chatgpt, "_WINDOWS", True)
    monkeypatch.setattr(windows_codex, "system_directory", lambda: tmp_path)
    env = dict.fromkeys(["OPENAI_API_KEY", "CODEX_API_KEY", "FREEFALL_OWNER_TOKEN", "OTHER_SECRET"], "private")
    env.update(USERPROFILE="profile", LOCALAPPDATA="local", PATH="untrusted")
    safe = chatgpt.child_env("codex.exe", env)
    assert safe["USERPROFILE"] == "profile" and safe["LOCALAPPDATA"] == "local"
    assert safe["PATH"] == str(tmp_path)
    assert "private" not in safe.values()


def test_login_only_runs_on_request_and_checks_status_afterwards(monkeypatch):
    calls = []
    monkeypatch.setattr(chatgpt, "find_codex", lambda: "trusted.exe")
    monkeypatch.setattr(chatgpt, "child_env", lambda path: {})
    monkeypatch.setattr(chatgpt, "login_status", lambda path: calls.append("check") or "chatgpt")
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0, raising=False)
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: calls.append(args))
    assert windows_codex.account("status") == "chatgpt"
    assert calls == ["check"]
    assert windows_codex.account("login") == "chatgpt"
    assert calls == ["check", ["trusted.exe", "login"], "check"]
    monkeypatch.setattr(chatgpt, "find_codex", lambda: None)
    assert windows_codex.account("login") == "missing"


@pytest.mark.parametrize(
    "mode, failure",
    [
        ("lines", None),
        ("api-key", "requires a ChatGPT sign-in"),
        ("signed-out", "not signed in"),
        ("mcp-still-on", "still on"),
        ("no-shell-feature", "cannot turn off shell_tool"),
    ],
)
def test_windows_plan_provider_over_stdio(mode, failure, tmp_path, monkeypatch):
    """Use the Python stub directly so Windows needs neither a shebang nor an installed CLI."""
    monkeypatch.setattr(chatgpt, "_WINDOWS", True)
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0, raising=False)
    log = tmp_path / "wire.jsonl"
    env = {
        **{key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP") if key in os.environ},
        "CODEX_STUB_MODE": mode,
        "CODEX_STUB_LOG": str(log),
        "CODEX_STUB_LINES": json.dumps([["press ctrl+t", 'done "opened"']]),
    }

    def command(argv):
        return [sys.executable, "-I", str(STUB), *argv[1:]]

    def run(argv):
        return subprocess.run(command(argv), env=env, cwd=tmp_path, capture_output=True, text=True, timeout=15)

    async def task():
        argv = chatgpt.launch_argv("codex.exe", run)
        assert 'model_provider="openai"' in argv
        provider = chatgpt.ChatGPTProvider(
            "default",
            argv=argv,
            workdir=str(tmp_path / "work"),
            transport_factory=lambda args, cwd: chatgpt.ProcessTransport(command(args), cwd, env),
        )
        try:
            return "".join([s async for s in provider.stream([Message("user", "Open a new tab")])])
        finally:
            await chatgpt.close_all()

    if failure:
        with pytest.raises(ProviderError, match=failure):
            asyncio.run(task())
        assert '"thread/start"' not in log.read_text(encoding="utf-8")
    else:
        assert asyncio.run(task()) == 'press ctrl+t\ndone "opened"\n'
        assert '"turn/start"' in log.read_text(encoding="utf-8")
