"""The live bar for Windows (clients/windows/live-bar): what it asks, what counts
as an answer, which app it opens and whom it trusts. Offline: no screen, no input."""

from __future__ import annotations

import asyncio
import importlib.util
import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

if sys.platform != "win32":
    pytest.skip("the live bar is for Windows only", allow_module_level=True)

from freefall import commands
from freefall.act.executor import Executor
from freefall.brain import prompt
from freefall.brain.loop import Brain
from freefall.decide.local import LocalDecider
from freefall.safety import gate
from freefall.server import dispatch

FOLDER = Path(__file__).parents[1] / "clients/windows/live-bar"


@pytest.fixture
def bar(monkeypatch):
    """The module, with everything it replaces in Freefall put back afterwards."""
    spec = importlib.util.spec_from_file_location("freefall_live_under_test", FOLDER / "freefall_live.py")
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    for owner, name in [
        (gate.SafetyGate, "assess"),
        (Brain, "_ask_terminal"),
        (Brain, "_finalize"),
        (Brain, "refuses_draw"),
        (Brain, "_turn"),
        (dispatch.WireGate, "ask"),
        (Executor, "execute"),
    ]:
        monkeypatch.setattr(owner, name, getattr(owner, name))
    monkeypatch.setitem(prompt._PROMPTS, "windows", prompt._PROMPTS["windows"])
    monkeypatch.setattr(module, "ASK_ONCE", False)
    return module


def decide(bar, monkeypatch, task, lines, answers):
    """What happens to each line of a task, and which questions were asked."""
    asked, left = [], iter(answers)

    async def answer(self, confirm, cmd, verdict):
        asked.append(verdict.reason)
        return next(left)

    monkeypatch.setattr(Brain, "_ask_terminal", answer)
    bar.AGREED.clear()
    bar.add_questions()

    async def run():
        async def confirm(cmd, verdict):
            return await Brain._ask_terminal(None, None, cmd, verdict)

        safety = gate.SafetyGate(LocalDecider(), live=True, platform="windows", confirm=confirm)
        out = []
        for i, line in enumerate(lines):
            cmd = commands.parse_line(line, width=1920, height=1080, index=i)
            out.append((await safety.finalize(cmd, await safety.assess(cmd, None, f"Task: {task}"))).action)
        return out

    return asyncio.run(run()), asked


def test_by_default_every_question_of_freefall_is_asked(bar, monkeypatch):
    steps = ["click 400 300", 'type "hi bob"', "press return"]
    done, asked = decide(bar, monkeypatch, "send Bob the report", steps, [True, True, False])
    assert (done, len(asked)) == (["allow", "allow", "deny"], 3)


def test_the_setting_asks_once_for_each_kind(bar, monkeypatch):
    monkeypatch.setattr(bar, "ASK_ONCE", True)
    steps = ["press alt+f4", "press alt+f4", "press shift+delete"]
    done, asked = decide(bar, monkeypatch, "tidy up", steps, [True, True])
    assert (done, len(asked)) == (["allow"] * 3, 2)


def test_with_the_setting_a_no_is_not_a_yes_for_later(bar, monkeypatch):
    monkeypatch.setattr(bar, "ASK_ONCE", True)
    done, asked = decide(bar, monkeypatch, "send Bob it", ["click 400 300", "click 500 300"], [False, False])
    assert (done, len(asked)) == (["deny", "deny"], 2)


@pytest.mark.parametrize("once", [False, True])
def test_what_freefall_refuses_stays_refused(bar, monkeypatch, once):
    monkeypatch.setattr(bar, "ASK_ONCE", once)
    done, asked = decide(bar, monkeypatch, "clean up", ['type "format c: /q"', 'type "rm -rf /"'], [True, True])
    assert (done, asked) == (["deny", "deny"], [])


def test_the_setting_is_off_unless_it_says_true(bar, monkeypatch, tmp_path):
    monkeypatch.setattr(bar, "__file__", str(tmp_path / "freefall_live.py"))
    assert bar.setting("ask_once_per_task") is False
    for text, on in [
        ("{", False),
        ("[]", False),
        ('{"ask_once_per_task": "yes"}', False),
        ('{"ask_once_per_task": true}', True),
    ]:
        (tmp_path / "settings.json").write_text(text, "utf-8")
        assert bar.setting("ask_once_per_task") is on


def test_no_answer_and_stop_are_a_no(bar):
    out = io.StringIO()
    link = bar.Link(out)
    assert link.ask("Click Send?", "", "Yes", seconds=0.05) is False
    link.listen(iter(['{"stop": true}']))
    assert link.stopped and link.ask("Click Send?", "", "Yes") is False
    assert [json.loads(line)["ev"] for line in out.getvalue().splitlines()] == ["ask", "unask", "unask"]


def test_an_answer_belongs_to_its_question(bar):
    class Out(io.StringIO):
        def flush(self):
            last = json.loads(self.getvalue().splitlines()[-1])
            if last["ev"] == "ask":
                link.listen(iter(['{"answer": 999, "yes": true}', json.dumps({"answer": last["id"], "yes": True})]))

    link = bar.Link(Out())
    assert link.ask("Click Send?", "", "Yes", seconds=1) is True


def test_open_finds_the_app_that_was_meant(bar):
    bar.APPS[:] = [
        ("الحاسبة", "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"),
        ("Notepad", "Microsoft.WindowsNotepad_8wekyb3d8bbwe!App"),
        ("Photo One", "one"),
        ("Photo Two", "two"),
    ]
    bar._apps_read.set()
    assert bar.find_app("Calculator") == bar.APPS[0] == bar.find_app("الحاسبة")
    assert bar.find_app("notepad app") == bar.APPS[1]
    assert bar.find_app("photo") is None  # could be either
    assert bar.find_app("Photo Two") == bar.APPS[3]


def test_the_planner_is_told_to_open_apps_by_name(bar, monkeypatch):
    monkeypatch.setattr(bar, "read_apps", lambda: None)
    bar.add_open()
    text = prompt._PROMPTS["windows"]
    assert 'open "Name"' in text and "Press win to open Start" not in text


def test_a_program_that_others_can_change_is_not_trusted(bar, tmp_path):
    assert bar.trust_problem(Path(os.environ["SYSTEMROOT"], "System32", "cmd.exe")) is None
    mine = tmp_path / "codex.exe"
    mine.write_bytes(b"")
    subprocess.run(
        ["icacls", str(mine), "/inheritance:r", "/grant:r", "*S-1-5-32-544:F"], check=True, capture_output=True
    )
    assert bar.trust_problem(mine) is None
    subprocess.run(["icacls", str(mine), "/grant", "*S-1-1-0:M"], check=True, capture_output=True)  # everyone
    assert "S-1-1-0" in bar.trust_problem(mine)
    assert bar.trust_problem(tmp_path / "missing.exe")


def test_other_versions_of_freefall_are_refused(bar, monkeypatch, capsys):
    monkeypatch.setattr("freefall.__version__", "0.3.1")
    assert bar.main(["doctor"]) == 2
    assert "0.3.1" in capsys.readouterr().err


CSC = Path(os.environ.get("WINDIR", ""), "Microsoft.NET/Framework64/v4.0.30319/csc.exe")


@pytest.mark.skipif(not CSC.is_file(), reason="needs the C# compiler of .NET Framework")
def test_the_bar_builds(tmp_path):
    for name in ("build.cmd", "FreefallLive.cs", "Glass.cs", "FreefallLive.ico"):
        (tmp_path / name).write_bytes((FOLDER / name).read_bytes())
    r = subprocess.run(["cmd", "/d", "/c", str(tmp_path / "build.cmd")], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (tmp_path / "FreefallLive.exe").is_file()
