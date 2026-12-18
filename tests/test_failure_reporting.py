"""Specific task-stop notes and recovery hints for client refusals."""

import asyncio

from freefall.providers.fake import FakeProvider
from freefall.server.dispatch import MAX_RECOVERIES, RECOVERY_HINTS, recoverable
from brain_host import as_brain_host
from test_server import ack, client, send, until


def planner(monkeypatch, turns, seen):
    class Planner(FakeProvider):
        async def stream(self, messages, *a, **kw):
            seen.append((messages[0].content, messages[-1].content))
            for line in turns[min(len(seen), len(turns)) - 1]:
                yield line + "\n"

    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: Planner())
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")


def test_new_client_refusals_are_recoverable_but_unknown_still_stops():
    assert recoverable("no_frame_mapping", "background") == RECOVERY_HINTS["no_frame_mapping"]
    assert recoverable("selection_unverified", "dry-run") == RECOVERY_HINTS["selection_unverified"]
    assert recoverable("replacement_unverified", "background") == RECOVERY_HINTS["replacement_unverified"]
    assert recoverable("bad_command: parse error", "background") == RECOVERY_HINTS["bad_command"]
    assert recoverable("ax_focus_failed", "background") == RECOVERY_HINTS["ax_focus_failed"]
    assert recoverable("target_changed", "background") is None
    assert recoverable("something new", "background") is None
    assert recoverable("no_frame_mapping", "drive") is None


def test_a_frame_mapping_refusal_is_feedback_and_the_planner_recovers(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    seen = []
    planner(monkeypatch, [["click 10 10"], ['done "done"']], seen)

    async def run():
        async with client("background", platform="macos") as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            await send(ws, "input.text.append", text="search the web for kites")
            first = (await until(ws, "computer.commands"))["cmds"][0]
            await send(
                ws,
                "computer.command.results",
                results=[dict(cmd_id=first["cmd_id"], at=1, ok=False, error="no_frame_mapping")],
            )
            last = (await until(ws, "computer.commands"))["cmds"][0]
            assert last["line"] == 'done "done"'
            await ack(ws, last)
            await until(ws, "task.updated", state="done")
            assert not s.stopped

    asyncio.run(run())
    assert "click 10 10 did not run (no_frame_mapping)" in seen[1][1]


def test_stop_note_names_the_client_error_instead_of_generic_text(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    seen = []
    planner(monkeypatch, [["press cmd+l"], ['done "x"']], seen)

    async def run():
        async with client("background", platform="macos") as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            await send(ws, "input.text.append", text="go to the news site in Safari")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            await send(
                ws,
                "computer.command.results",
                results=[dict(cmd_id=c["cmd_id"], at=1, ok=False, error="target_changed")],
            )
            return await until(ws, "task.updated", state="stopped")

    stopped = asyncio.run(run())
    note = stopped["notes"][-1]
    assert note.startswith("Task stopped: press failed: target_changed")
    assert "command failed or denied" not in note


def test_declined_confirmation_stop_note_keeps_the_reason(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    seen = []
    planner(monkeypatch, [["press cmd+w"], ['done "x"']], seen)

    async def run():
        async with client("background", platform="macos") as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            await send(ws, "input.text.append", text="close this browser tab right away")
            q = await until(ws, "confirm.request")
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=False)
            return await until(ws, "task.updated", state="stopped")

    stopped = asyncio.run(run())
    note = stopped["notes"][-1]
    assert note.startswith("Task stopped: press denied:")
    assert "not confirmed" in note
    assert "command failed or denied" not in note


def test_recovery_cap_still_stops_with_the_specific_error(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    seen = []
    planner(monkeypatch, [[f"click {n} {n}"] for n in range(1, MAX_RECOVERIES + 3)], seen)

    async def run():
        async with client("background", platform="macos") as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            s.cfg.max_turns = 10
            await send(ws, "input.text.append", text="search the web for kites")
            for _ in range(MAX_RECOVERIES + 1):
                c = (await until(ws, "computer.commands"))["cmds"][0]
                await send(
                    ws,
                    "computer.command.results",
                    results=[dict(cmd_id=c["cmd_id"], at=1, ok=False, error="no_frame_mapping")],
                )
            return await until(ws, "task.updated", state="stopped")

    stopped = asyncio.run(run())
    note = stopped["notes"][-1]
    assert note.startswith("Task stopped: click failed: no_frame_mapping")
