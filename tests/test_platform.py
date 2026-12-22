"""`platform` in session.create: the planner, the safety gate and instant
commands use ctrl shortcuts for Windows and Linux clients, cmd for macOS."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from brain_host import as_brain_host
from ws_test_server import socket_dir, ws_connection

from freefall import instant, platforms
from freefall.brain.prompt import SYSTEM_PROMPT, GUIDE_PROMPT, system_prompt
from freefall.commands import parse_line
from freefall.config import Config
from freefall.safety.gate import SafetyGate
from freefall.server import Hub
from freefall.server.dispatch import WireGate
from freefall.server.session import PLATFORMS, Session
from test_server import frame, send, until


@pytest.mark.parametrize("platform", ["windows", "linux"])
def test_pc_prompts_use_ctrl_shortcuts(platform):
    p = system_prompt(platform=platform)
    assert f"operates a {platform.capitalize()} computer" in p
    for mac in ("cmd+l", "cmd+t", "cmd+space", "cmd+tab", "cmd+shift+t", "cmd+o", "cmd+shift+/", "macOS"):
        assert mac not in p, mac
    for pc in ("ctrl+l", "ctrl+t", "alt+tab", "ctrl+shift+t", "ctrl+o", "ctrl is the shortcut key"):
        assert pc in p, pc
    # Other parts of the prompt are unchanged.
    assert "Never send, delete, buy, post or submit" in p
    guide = system_prompt(platform=platform, guide=True)
    assert "their Mac" not in guide and "computer" in guide


def test_macos_prompt_and_the_fallback_to_the_brains_own_os(monkeypatch):
    mac = system_prompt(platform="macos")
    assert "operates a macOS computer" in mac and "cmd+l" in mac
    assert system_prompt(guide=True, platform="macos") == GUIDE_PROMPT
    with pytest.raises(ValueError):
        system_prompt(platform="amiga")
    # No platform named (older clients): the brain's own OS, as before.
    monkeypatch.setattr(platforms, "sys", SimpleNamespace(platform="darwin"))
    assert system_prompt() == mac
    monkeypatch.setattr(platforms, "sys", SimpleNamespace(platform="win32"))
    assert system_prompt() == system_prompt(platform="windows")
    assert SYSTEM_PROMPT in (mac, system_prompt(platform="windows"))
    # The norm1000 rewrite still applies on top.
    assert "0-1000 grid" in system_prompt("norm1000", platform="windows")


@pytest.mark.parametrize(
    ("host", "want"),
    [("win32", "windows"), ("linux", "linux"), ("linux2", "linux"), ("darwin", "macos")],
)
def test_own_platform_is_the_host_os(monkeypatch, host, want):
    monkeypatch.setattr(platforms, "sys", SimpleNamespace(platform=host))
    assert platforms.own_platform() == want
    # Exercise the real fallback before as_brain_host stubs it in session tests.
    assert platforms.resolve_platform(None) == ("windows" if host == "win32" else "macos")


@pytest.mark.parametrize("host", ["linux", "windows", "macos"])
def test_local_run_uses_the_host_platform(monkeypatch, tmp_path, host):
    from freefall import cli
    from freefall.brain import Brain
    from freefall.providers.fake import FakeProvider
    from test_voice_local import _fake_capture

    as_brain_host(monkeypatch, host)
    _fake_capture(monkeypatch)
    provider = FakeProvider(script=['note "sample"\n', 'done "ok"\n'])
    monkeypatch.setattr("freefall.providers.get_provider", lambda *_: provider)
    cfg = cli.Config(
        provider="fake:scripted",
        decider="fake",
        data_dir=str(tmp_path),
        runs_dir=str(tmp_path / "runs"),
        max_turns=1,
    )
    monkeypatch.setattr(cli, "load_config", lambda *_: cfg)
    seen = {}
    original = Brain.run

    async def record(self, task):
        seen["gate"] = self.gate.platform
        seen["brain"] = self.cfg.platform
        return await original(self, task)

    monkeypatch.setattr(Brain, "run", record)
    assert cli.main(["run", "--text", "hello", "--no-tap"]) == 0
    assert seen == {"gate": host, "brain": host}


def test_session_create_reads_the_platform(monkeypatch):
    async def create(**extra):
        s = Session(Config(provider="fake", decider="fake"))
        try:
            await s.create({"mode": "dry-run", "modes": ["dry-run"], **extra})
            return s.platform, s.brain().cfg.platform, WireGate(s, None)
        finally:
            s.tasks.close()

    # A Windows client talks to a brain on its own Windows machine.
    as_brain_host(monkeypatch, "windows")
    platform, planner, gate = asyncio.run(create(platform="windows"))
    assert (platform, planner, gate.platform) == ("windows", "windows", "windows")
    assert {"shift", "forwarddelete"} in gate.confirm_combos
    # Older clients can omit their OS. Even on a Linux host this keeps
    # the legacy macOS fallback, independent of the local CLI choice.
    for host in ("macos", "linux"):
        as_brain_host(monkeypatch, host)
        platform, planner, gate = asyncio.run(create())
        assert (platform, planner, gate.platform) == (None, None, "macos")
        assert {"shift", "forwarddelete"} not in gate.confirm_combos
    with pytest.raises(ValueError):
        asyncio.run(create(platform="beos"))
    with pytest.raises(ValueError):
        asyncio.run(create(platform=["windows"]))
    assert PLATFORMS == ("macos", "windows", "linux")


def test_gate_uses_the_clients_platform_not_the_brains(monkeypatch):
    # Each gate runs in a brain on its client's own OS (a client only talks to
    # a brain on its own machine, tests/brain_host.py).
    as_brain_host(monkeypatch, "windows")
    win = SafetyGate(platform="windows")
    # Deleting, closing, locking and Run ask by rule.
    assert win.rule_check(parse_line("press shift+del")).action == "confirm"
    assert win.rule_check(parse_line("press alt+f4")).action == "confirm"
    for line in ("press win+r", "press win+l"):
        assert win.rule_check(parse_line(line)).action == "confirm", line
    # cmd+backspace is {cmd, delete}; a Windows brain reads the word "delete"
    # as forward delete (act/keys.py normalize_key).
    assert win.rule_check(parse_line("press cmd+backspace")).action == "confirm", "macOS rules still hold"
    # A Windows client's typed text goes through the Windows shell deny rules.
    assert win.rule_check(parse_line('type "del /f /s /q *"')).action == "deny"
    # Navigation shortcuts skip the risk check on their own platform only.
    assert not win.needs_risk_check(parse_line("press ctrl+l"))
    assert win.needs_risk_check(parse_line("press cmd+l")), "Win+L is not a navigation shortcut"

    # This brain's own OS reads as macOS; the Linux client's gate follows Linux.
    as_brain_host(monkeypatch, "linux")
    assert platforms.local_platform() == "macos"
    linux = SafetyGate(platform="linux")
    assert linux.platform == "linux"
    assert linux.rule_check(parse_line("press shift+del")).action == "confirm"

    as_brain_host(monkeypatch, "macos")
    mac = SafetyGate(platform="macos")
    assert mac.rule_check(parse_line("press shift+del")) is None
    assert mac.rule_check(parse_line('type "del /f /s /q *"')) is None
    assert mac.needs_risk_check(parse_line("press ctrl+l"))
    assert not mac.needs_risk_check(parse_line("press cmd+l"))
    with pytest.raises(ValueError):
        SafetyGate(platform="os2")


def test_instant_zoom_uses_ctrl_off_macos():
    assert instant.match("zoom in", platform="macos").keys == ("cmd", "=")
    assert instant.match("zoom in", platform="windows").keys == ("control", "=")
    assert instant.match("zoom out", platform="linux").keys == ("control", "-")
    assert instant.match("next tab", platform="windows").keys == ("control", "tab")


def test_a_windows_session_plans_ctrl_end_to_end(monkeypatch):
    as_brain_host(monkeypatch, "windows")

    async def run():
        hub = Hub(Config(provider="fake", decider="fake", stt="fake:search"))
        with socket_dir() as tmp:
            async with ws_connection(hub.websocket, tmp + "/ws") as ws:
                await send(ws, "session.create", mode="dry-run", modes=["dry-run"], platform="windows")
                await until(ws, "session.created", brain="freefall/0.2")
                await ws.send(frame())
                await send(ws, "media.frame.meta", seq=17, display=1)
                s = next(iter(hub.sessions))
                await s.ring.wait_first()
                await send(ws, "input.text.append", text="zoom in")
                async with asyncio.timeout(5):
                    while True:
                        event = json.loads(await ws.recv())
                        if event["type"] == "computer.commands":
                            return [c["line"] for c in event["data"]["cmds"]]

    lines = asyncio.run(run())
    assert lines == ["press control+="], lines
