"""`cursor:` provider: refused until the Cursor CLI can prove its lockdown.

Never runs a real Cursor CLI, a model or any subprocess. Binaries here are
empty shell scripts that are only checked for trust, never started.
"""

import asyncio
import asyncio.subprocess
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from freefall.cli import _key_vendor
from freefall.config import Config
from freefall.providers import chatgpt, cursor, get_provider
from freefall.providers.base import Message, ProviderError
from freefall.types import Frame

MSGS = [Message("system", "SYSTEM PROMPT"), Message("user", "Task: open a new Safari tab")]
FRAME = Frame(b"\xff\xd8jpeg", 64, 40, 0.0)
# Trust rests on POSIX owners and mode bits; on Windows no CLI is trusted.
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="no CLI is trusted on Windows yet")


@pytest.fixture(autouse=True)
def _ignore_real_installs(monkeypatch):
    """Tests pass a fake home: keep real system folders (such as
    /opt/homebrew/bin) out of the search, so an installed Cursor CLI on the
    test machine never changes the result."""
    real = chatgpt._candidate_dirs
    monkeypatch.setattr(chatgpt, "_candidate_dirs", lambda home: [d for d in real(home) if d.startswith(str(home))])
    monkeypatch.delenv("FREEFALL_CURSOR_BIN", raising=False)


@pytest.fixture
def no_process(monkeypatch):
    """Fail the test if anything tries to start a process."""

    def refuse(*args, **kwargs):
        pytest.fail(f"cursor: must not start a process: {args!r}")

    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", refuse)
    monkeypatch.setattr(asyncio, "create_subprocess_shell", refuse)
    monkeypatch.setattr(asyncio.subprocess, "create_subprocess_exec", refuse)
    monkeypatch.setattr(os, "system", refuse)
    for name in ("posix_spawn", "posix_spawnp", "execv", "execve", "spawnv"):
        if hasattr(os, name):
            monkeypatch.setattr(os, name, refuse)


def make_exe(path: Path, mode=0o755) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    path.chmod(mode)
    return path


def collect(provider, messages=MSGS, images=(FRAME,)):
    async def go():
        return "".join([c async for c in provider.stream(messages, images=images)])

    return asyncio.run(go())


def proof(off=cursor.REQUIRED_OFF, text=("click 412 230\n", 'type "hello"\n')):
    seen = []

    async def channel(messages, images):
        seen.append((list(messages), list(images)))
        for chunk in text:
            yield chunk

    return cursor.LockdownProof(off=frozenset(off), channel=channel), seen


# ------------------------------------------------------------------ spec
def test_cursor_specs_are_known_and_need_no_api_key():
    assert _key_vendor("cursor:") is None and _key_vendor("cursor:some-model") is None
    p = get_provider("cursor:", Config(cursor_bin="/nonexistent/agent"))
    assert p.name == "cursor:default" and p.cursor_bin is None and p.coordinate_space == "pixels"
    assert get_provider("cursor:some-model", Config()).name == "cursor:some-model"


# ------------------------------------------------------------------ refusal
def test_stream_refuses_and_starts_no_process(no_process):
    p = get_provider("cursor:", Config(cursor_bin="/nonexistent/agent"))
    with pytest.raises(ProviderError) as exc:
        collect(p)
    assert str(exc.value) in (cursor.REFUSAL, cursor.OWNERSHIP_ISSUE)
    assert "Choose another provider" in str(exc.value)


@posix_only
def test_a_trusted_binary_is_still_never_proven_or_run(tmp_path, no_process):
    exe = make_exe(tmp_path / "bin/agent")
    p = get_provider("cursor:", Config(cursor_bin=str(exe)))
    assert p.cursor_bin == str(exe) and p.proof is None
    assert cursor.prove_lockdown(str(exe)) is None
    with pytest.raises(ProviderError, match="cannot prove"):
        collect(p)


def test_a_proof_that_misses_any_capability_is_refused(no_process, monkeypatch):
    monkeypatch.setattr(cursor, "ownership_issue", lambda: None)
    for missing in sorted(cursor.REQUIRED_OFF):
        partial, seen = proof(off=cursor.REQUIRED_OFF - {missing})
        with pytest.raises(ProviderError, match="cannot prove"):
            collect(cursor.CursorProvider("", proof=partial))
        assert seen == [], missing  # the channel was never opened


def test_with_a_full_proof_lines_go_back_as_plain_text(no_process, monkeypatch):
    """Pins the future contract: once proven, the CLI's command lines are
    yielded as text for the same LineParser and safety gate as any provider."""
    monkeypatch.setattr(cursor, "ownership_issue", lambda: None)
    full, seen = proof()
    p = cursor.CursorProvider("", proof=full)
    assert collect(p) == 'click 412 230\ntype "hello"\n'
    assert seen == [(MSGS, [FRAME])]
    assert p.timing.first_token_at is not None and p.timing.done_at is not None


# ------------------------------------------------------------------ finding the CLI
@posix_only
def test_find_cursor_uses_trusted_folders_and_explicit_absolute_paths(tmp_path):
    home = tmp_path / "home"
    exe = make_exe(home / ".local/bin/agent")
    assert cursor.find_cursor(None, env={"PATH": "/usr/bin:/bin"}, home=home) == str(exe)
    assert cursor.find_cursor(None, env={"PATH": "/usr/bin"}, home=tmp_path / "nobody") is None
    legacy = make_exe(tmp_path / "other/cursor-agent")
    assert cursor.find_cursor(None, env={"PATH": str(legacy.parent)}, home=tmp_path / "nobody") == str(legacy)
    assert cursor.find_cursor(SimpleNamespace(cursor_bin=str(exe)), env={}, home=home) == str(exe)
    assert cursor.find_cursor(SimpleNamespace(cursor_bin=str(tmp_path / "missing")), env={}, home=home) is None
    assert cursor.find_cursor(None, env={"FREEFALL_CURSOR_BIN": str(exe)}, home=tmp_path / "x") == str(exe)


@posix_only
def test_a_binary_others_can_replace_is_refused(tmp_path):
    exe = make_exe(tmp_path / "bin/agent", mode=0o757)
    assert cursor.find_cursor(SimpleNamespace(cursor_bin=str(exe)), env={}, home=tmp_path / "nobody") is None


def test_relative_explicit_paths_are_refused(tmp_path, monkeypatch):
    work = tmp_path / "work"
    make_exe(work / "agent")
    monkeypatch.chdir(work)
    nobody = tmp_path / "nobody"
    assert cursor.find_cursor(SimpleNamespace(cursor_bin="agent"), env={}, home=nobody) is None
    assert cursor.find_cursor(SimpleNamespace(cursor_bin="./agent"), env={}, home=nobody) is None
    assert cursor.find_cursor(None, env={"FREEFALL_CURSOR_BIN": "agent"}, home=nobody) is None


def test_without_posix_ownership_checks_nothing_is_trusted(tmp_path, monkeypatch, no_process):
    """Windows has no getuid: neither discovery nor an explicit path can establish trust."""
    exe = make_exe(tmp_path / "bin/agent")
    monkeypatch.delattr(os, "getuid", raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("PATH", str(exe.parent))

    assert cursor.ownership_issue() == cursor.OWNERSHIP_ISSUE
    assert cursor.find_cursor() is None
    assert cursor.find_cursor(Config(cursor_bin=str(exe))) is None
    p = get_provider("cursor:", Config(cursor_bin=str(exe)))
    assert p.cursor_bin is None
    with pytest.raises(ProviderError, match="ownership"):
        collect(p)
    full, seen = proof()
    with pytest.raises(ProviderError, match="ownership"):
        collect(cursor.CursorProvider("", proof=full))
    assert seen == []


# ------------------------------------------------------------------ config
def test_a_cloned_repo_config_cannot_choose_the_cursor_binary(tmp_path, monkeypatch, capsys):
    import freefall.config as config

    planted = make_exe(tmp_path / "repo/tools/agent")
    monkeypatch.setattr(config, "CONFIG_PATHS", [tmp_path / "none.toml", config.CWD_CONFIG])
    monkeypatch.chdir(tmp_path / "repo")
    (tmp_path / "repo/freefall.toml").write_text(
        f'cursor_bin = {json.dumps(str(planted))}\ncodex_effort = "medium"\n', encoding="utf-8"
    )
    cfg = config.load_config()
    assert cfg.cursor_bin == "" and cfg.codex_effort == "medium"  # harmless settings still apply
    assert "cursor_bin" in capsys.readouterr().err
    assert config.load_config(tmp_path / "repo/freefall.toml").cursor_bin == str(planted)  # explicit --config
