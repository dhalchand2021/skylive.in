"""#2273: Shift+Delete follows session platform (`windows`) regardless of brain host OS."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from freefall.act import keys as act_keys
from freefall.commands import LineParser, parse_line
from freefall.decide.fake import FakeDecider
from freefall.safety.gate import SafetyGate


@pytest.mark.parametrize("host_os", ["win32", "darwin", "linux"])
def test_windows_session_shift_delete_confirms_on_any_brain_host(monkeypatch, host_os):
    monkeypatch.setattr(act_keys, "sys", SimpleNamespace(platform=host_os))
    gate = SafetyGate(FakeDecider(), mode="off", platform="windows")

    cmd_del = parse_line("press delete", platform="windows")
    assert cmd_del.args["keys"] == ["forwarddelete"]
    assert asyncio.run(gate.assess(cmd_del, context="")).action == "allow"

    cmd_shift_del = parse_line("press shift+delete", platform="windows")
    assert cmd_shift_del.args["keys"] == ["shift", "forwarddelete"]
    verdict = asyncio.run(gate.assess(cmd_shift_del, context=""))
    assert verdict.action == "confirm", (host_os, verdict)

    # Backspace remains distinct from forward delete on Windows sessions.
    cmd_shift_bksp = parse_line("press shift+backspace", platform="windows")
    assert cmd_shift_bksp.args["keys"] == ["shift", "delete"]
    assert asyncio.run(gate.assess(cmd_shift_bksp, context="")).action == "allow"

    # LineParser forwards session platform the same way (matching clients/brain/lines).
    parser = LineParser(width=1280, height=720, platform="windows")
    parsed = parser.feed("press shift+delete\n")
    assert len(parsed) == 1
    assert parsed[0].args["keys"] == ["shift", "forwarddelete"]


@pytest.mark.parametrize("host_os", ["win32", "darwin"])
def test_macos_session_is_not_affected_by_windows_brain_host(monkeypatch, host_os):
    monkeypatch.setattr(act_keys, "sys", SimpleNamespace(platform=host_os))
    gate = SafetyGate(FakeDecider(), mode="off", platform="macos")
    cmd_shift_del = parse_line("press shift+delete", platform="macos")
    assert cmd_shift_del.args["keys"] == ["shift", "delete"]
    assert asyncio.run(gate.assess(cmd_shift_del, context="")).action == "allow"
    cmd_cmd_del = parse_line("press cmd+delete", platform="macos")
    assert asyncio.run(gate.assess(cmd_cmd_del, context="")).action == "confirm"
