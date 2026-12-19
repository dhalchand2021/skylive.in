"""Unit tests for the Antigravity (`agy` CLI) provider and Gemini 4 thinking/budget."""

from __future__ import annotations

import asyncio
import json
import os
import stat
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from freefall.brain.loop import REFUSED_TURNS_LIMIT, Brain, BrainConfig
from freefall.capture.ring import FrameRing
from freefall.cli import antigravity_plan_check, _key_vendor
from freefall.clock import SessionClock
from freefall.config import CWD_CONFIG_UNTRUSTED, Config, load_config
from freefall.providers import get_provider
from freefall.providers.antigravity import (
    AntigravityProvider,
    build_prompt,
    child_env,
    find_agy,
    login_status,
)
from freefall.providers.base import Frame, Message, ProviderError
from freefall.providers.gemini import (
    MAX_OUTPUT_CAP,
    THINKING_HEADROOM,
    _drop_thinking_for_retry,
    build_payload,
    default_thinking,
    output_budget,
)
from freefall.safety.gate import SafetyGate


def _make_exec(path: Path, body: str = "#!/bin/sh\nexit 0\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o755)
    path.write_text(body)
    os.chmod(path, 0o755)
    return path


# ----------------------------------------------------------------- find_agy
def test_find_agy_explicit_and_candidate_dirs(tmp_path):
    if sys.platform == "win32":
        pytest.skip("POSIX ownership checks")
    home = tmp_path / "home"
    local_bin = home / ".local/bin"
    agy = _make_exec(local_bin / "agy")

    # Explicit config agy_bin
    assert find_agy(Config(agy_bin=str(agy)), env={}, home=home) == str(agy)
    # Explicit FREEFALL_AGY_BIN
    assert find_agy(Config(), env={"FREEFALL_AGY_BIN": str(agy)}, home=home) == str(agy)
    # Relative explicit path rejected
    assert find_agy(Config(agy_bin="relative/agy"), env={}, home=home) is None
    # Candidate dir (~/.local/bin) lookup
    assert find_agy(Config(), env={"PATH": ""}, home=home) == str(agy)


def test_find_agy_rejects_world_writable(tmp_path):
    if sys.platform == "win32":
        pytest.skip("POSIX ownership checks")
    bad = _make_exec(tmp_path / "bin" / "agy")
    os.chmod(bad, 0o777)
    assert find_agy(Config(agy_bin=str(bad)), env={}) is None


def test_agy_bin_untrusted_in_cwd_config(tmp_path, monkeypatch):
    assert "agy_bin" in CWD_CONFIG_UNTRUSTED
    monkeypatch.chdir(tmp_path)
    (tmp_path / "freefall.toml").write_text('agy_bin = "/tmp/evil-agy"\n')
    cfg = load_config()
    assert cfg.agy_bin == ""


# ------------------------------------------------------------- login_status
def test_login_status_exit_codes():
    assert login_status("/usr/local/bin/agy", run=lambda argv: SimpleNamespace(returncode=0, stdout="secret-email", stderr="")) == "signed-in"
    assert login_status("/usr/local/bin/agy", run=lambda argv: SimpleNamespace(returncode=1, stdout="err", stderr="")) == "signed-out"
    assert login_status("/usr/local/bin/agy", run=lambda argv: None) == "unknown"


# --------------------------------------------------------------- child_env
def test_child_env_strips_api_keys(tmp_path):
    if sys.platform == "win32":
        pytest.skip("POSIX ownership checks")
    agy = _make_exec(tmp_path / "bin" / "agy")
    env = child_env(
        str(agy),
        env={
            "HOME": str(tmp_path),
            "OPENAI_API_KEY": "sk-secret",
            "GEMINI_API_KEY": "AIza-secret",
            "HTTPS_PROXY": "http://127.0.0.1:8080",
            "LC_ALL": "en_US.UTF-8",
        },
        home=tmp_path,
    )
    assert "OPENAI_API_KEY" not in env
    assert "GEMINI_API_KEY" not in env
    assert env["HTTPS_PROXY"] == "http://127.0.0.1:8080"
    assert env["LC_ALL"] == "en_US.UTF-8"
    assert str(tmp_path / "bin") in env["PATH"].split(os.pathsep)


# ---------------------------------------------------------- registry & CLI
def test_registry_and_coordinate_space():
    p_default = get_provider("antigravity:", Config())
    assert isinstance(p_default, AntigravityProvider)
    assert p_default.name == "antigravity:default"
    assert p_default.coordinate_space == "pixels"

    p_gem = get_provider("agy:gemini-4-hydrogen", Config())
    assert isinstance(p_gem, AntigravityProvider)
    assert p_gem.name == "antigravity:gemini-4-hydrogen"
    assert p_gem.coordinate_space == "norm1000"

    assert _key_vendor("antigravity:") is None
    assert _key_vendor("agy:gemini-4-hydrogen") is None


def test_antigravity_plan_check():
    line, fix = antigravity_plan_check(Config(provider="antigravity:"), find=lambda _: None)
    assert "not found" in line
    assert fix is not None

    line, fix = antigravity_plan_check(Config(provider="openrouter:foo"), find=lambda _: None)
    assert fix is None

    line, fix = antigravity_plan_check(
        Config(provider="agy:gemini-4-hydrogen"),
        find=lambda _: "/usr/local/bin/agy",
        status=lambda _: "signed-in",
    )
    assert "signed in" in line and "selected" in line
    assert fix is None

    line, fix = antigravity_plan_check(
        Config(provider="antigravity:"),
        find=lambda _: "/usr/local/bin/agy",
        status=lambda _: "signed-out",
    )
    assert "not signed in" in line
    assert fix is not None and "agy login" in fix


# ----------------------------------------------- AntigravityProvider.stream
def test_stream_ndjson_result_usage_and_temp_cleanup(tmp_path):
    if sys.platform == "win32":
        pytest.skip("POSIX fake agy script")
    record = tmp_path / "record.json"
    fake_agy = _make_exec(
        tmp_path / "bin" / "agy",
        f"""#!{sys.executable}
import json, os, sys
cwd = os.getcwd()
files = sorted(os.listdir(cwd))
modes = {{f: oct(os.stat(os.path.join(cwd, f)).st_mode & 0o777) for f in files}}
with open({str(record)!r}, "w") as fh:
    json.dump({{"argv": sys.argv[1:], "cwd": cwd, "cwd_mode": oct(os.stat(cwd).st_mode & 0o777), "files": files, "modes": modes}}, fh)
print(json.dumps({{"type": "assistant", "delta": "click 100 200\\n"}}))
print(json.dumps({{"type": "result", "response": "click 100 200\\n", "usage": {{"input_tokens": 123, "output_tokens": 45}}}}))
""",
    )
    frame = Frame(b"\x89PNG\r\n\x1a\nfake-png", 800, 600, 0.0)
    provider = AntigravityProvider("gemini-4-hydrogen", agy_bin=str(fake_agy))

    async def _run():
        chunks = []
        async for c in provider.stream([Message("system", "sys"), Message("user", "hi")], images=[frame]):
            chunks.append(c)
        return "".join(chunks)

    out = asyncio.run(_run())
    assert out == "click 100 200\n"
    assert provider.timing.input_tokens == 123
    assert provider.timing.output_tokens == 45
    assert provider.timing.done_at is not None

    info = json.loads(record.read_text())
    assert "--output-format" in info["argv"] and "stream-json" in info["argv"]
    assert "--disable-slash-commands" in info["argv"]
    assert "--mode" in info["argv"] and "plan" in info["argv"]
    assert "--sandbox" in info["argv"]
    assert "--model" in info["argv"] and "gemini-4-hydrogen" in info["argv"]
    assert info["cwd_mode"] == "0o700"
    assert info["files"] == ["frame_1.png"]
    assert info["modes"]["frame_1.png"] == "0o600"
    # Temp dir cleaned up in finally:
    assert not Path(info["cwd"]).exists()


def test_stream_result_response_fallback_when_no_deltas(tmp_path):
    if sys.platform == "win32":
        pytest.skip("POSIX fake agy script")
    fake_agy = _make_exec(
        tmp_path / "bin" / "agy",
        f"""#!{sys.executable}
import json
print(json.dumps({{"type": "result", "response": "done \\"ok\\"\\n", "usage": {{"inputTokens": 10, "outputTokens": 5}}}}))
""",
    )
    provider = AntigravityProvider("", agy_bin=str(fake_agy))

    async def _run():
        return "".join([c async for c in provider.stream([Message("user", "hi")])])

    assert asyncio.run(_run()) == 'done "ok"\n'
    assert provider.timing.input_tokens == 10
    assert provider.timing.output_tokens == 5


def test_stream_raises_provider_error_on_agy_error(tmp_path):
    if sys.platform == "win32":
        pytest.skip("POSIX fake agy script")
    fake_agy = _make_exec(
        tmp_path / "bin" / "agy",
        f"""#!{sys.executable}
import json
print(json.dumps({{"type": "result", "error": {{"code": "AGY_ERROR", "message": "not signed in"}}}}))
""",
    )
    provider = AntigravityProvider("", agy_bin=str(fake_agy))

    async def _run():
        return [c async for c in provider.stream([Message("user", "hi")])]

    with pytest.raises(ProviderError, match="not signed in"):
        asyncio.run(_run())


# ---------------------------------------------- Gemini 4 thinking & budget
def test_gemini4_default_thinking():
    assert default_thinking("gemini-4-hydrogen") == {"thinkingLevel": "low"}
    assert default_thinking("gemini-4.0-pro") == {"thinkingLevel": "low"}
    assert default_thinking("gemini-helium") == {"thinkingLevel": "low"}
    assert default_thinking("gemini-neon") == {"thinkingLevel": "low"}
    assert default_thinking("gemini-carbon") == {"thinkingLevel": "low"}
    assert default_thinking("gemini-hydrogen") == {"thinkingLevel": "low"}
    assert default_thinking("gemini-argon") == {"thinkingLevel": "low"}
    assert default_thinking("gemini-helium-live") is None
    assert default_thinking("gemini-helium-image") is None
    assert output_budget(600, default_thinking("gemini-helium")) == 600 + THINKING_HEADROOM
    assert default_thinking("gemini-4-live") is None
    assert default_thinking("gemini-4-image") is None
    assert default_thinking("gemini-4-tts") is None
    assert default_thinking("gemini-4-embedding") is None
    assert default_thinking("gemini-4-decision") is None
    assert default_thinking("gemini-3.8-flash") == {"thinkingLevel": "low"}
    assert default_thinking("gemini-3.5-flash-lite") == {"thinkingLevel": "minimal"}
    assert default_thinking("gemini-2.5-flash") == {"thinkingBudget": 0}
    assert default_thinking("gemini-2.5-pro") is None


def test_gemini_output_budget_and_retry():
    assert output_budget(600, {"thinkingBudget": 0}) == 600
    assert output_budget(600, {"thinkingLevel": "minimal"}) == 600
    assert output_budget(600, {"thinkingLevel": "low"}) == 600 + THINKING_HEADROOM
    assert output_budget(600, None) == 600 + THINKING_HEADROOM
    assert output_budget(MAX_OUTPUT_CAP + 100, {"thinkingLevel": "low"}) == MAX_OUTPUT_CAP + 100
    assert output_budget(MAX_OUTPUT_CAP - 100, {"thinkingLevel": "low"}) == MAX_OUTPUT_CAP

    payload = build_payload([Message("user", "hi")], (), 600, {"thinkingLevel": "low"})
    assert payload["generationConfig"]["maxOutputTokens"] == 600 + THINKING_HEADROOM
    assert _drop_thinking_for_retry(payload, ProviderError("HTTP 400 from generativelanguage.googleapis.com: bad"))
    assert "thinkingConfig" not in payload["generationConfig"]
    assert not _drop_thinking_for_retry(payload, ProviderError("HTTP 400 from generativelanguage.googleapis.com: bad"))
    assert not _drop_thinking_for_retry(
        {"generationConfig": {"thinkingConfig": {"thinkingLevel": "low"}}},
        ProviderError("Gemini error: INVALID_ARGUMENT: HTTP 400"),
    )


# ----------------------------------------- Brain loop: refused streak & empty
class _ScriptedProvider:
    name = "test:scripted"
    supports_images = True
    supports_audio_in = False
    coordinate_space = "pixels"

    def __init__(self, replies: list[str]):
        self._replies = list(replies)
        self.timing = None

    async def stream(self, messages, *, images=(), tools=(), max_tokens=800):
        reply = self._replies.pop(0) if self._replies else ""
        if reply:
            yield reply


class _DummyExecutor:
    def __init__(self):
        from freefall.act.events import HeldState
        from freefall.safety.killswitch import KillSwitch

        self.held = HeldState()
        self.killswitch = KillSwitch()

    async def execute(self, cmd, frame):
        from freefall.act.executor import ExecResult

        return ExecResult(cmd)

    def release_all(self):
        return []


def test_brain_stops_stuck_after_refused_turns_limit():
    ring = FrameRing(4)
    ring.push(Frame(b"jpg", 800, 600, 0.0), seq=1)
    ex = _DummyExecutor()
    prov = _ScriptedProvider(["press cmd+space\n"] * (REFUSED_TURNS_LIMIT + 2))
    brain = Brain(
        provider=prov,
        decider=None,
        ring=ring,
        executor=ex,
        gate=SafetyGate(None, live=False),
        clock=SessionClock(),
        printer=lambda _: None,
        config=BrainConfig(max_turns=6, dry_run=True, background=True, verify_done=False),
    )
    res = asyncio.run(brain.run("open safari"))
    assert res.status == "stuck"
    assert res.turns == REFUSED_TURNS_LIMIT
    assert "refused" in (res.error or "")


def test_brain_errors_on_empty_planner_reply():
    ring = FrameRing(4)
    ring.push(Frame(b"jpg", 800, 600, 0.0), seq=1)
    ex = _DummyExecutor()
    prov = _ScriptedProvider([""])
    brain = Brain(
        provider=prov,
        decider=None,
        ring=ring,
        executor=ex,
        gate=SafetyGate(None, live=False),
        clock=SessionClock(),
        printer=lambda _: None,
        config=BrainConfig(max_turns=3, dry_run=True, verify_done=False),
    )
    res = asyncio.run(brain.run("do something"))
    assert res.status == "error"
    assert "no text" in (res.error or "")
