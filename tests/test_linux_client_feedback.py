"""Linux Background retries should not repeat instructions the client will refuse."""

import asyncio

import pytest

from brain_host import as_brain_host
from freefall.providers.fake import FakeProvider
from test_background_recovery import refuse
from test_elements import FIELD, payload
from test_server import ack, client, send, until
from test_settle_race import frame


# Full refusals from clients/core/src/session.rs and clients/linux/src/input.rs.
@pytest.mark.parametrize(
    "line, refusal, misleading",
    [
        (
            "focus #1",
            "background_focus: focusing would steal the foreground in Background mode; use coordinates or Drive mode",
            "use coordinates or Drive mode",
        ),
        (
            "click 44 18",
            "bad_command: background mode on Linux acts on elements only "
            "(press #N, type #N, focus #N); pointer and keys need drive mode",
            "press #N, type #N, focus #N",
        ),
    ],
    ids=["focus", "elements-only"],
)
def test_linux_background_retry_omits_conflicting_client_advice(monkeypatch, line, refusal, misleading):
    as_brain_host(monkeypatch, "linux")
    retry = 'type #1 "hello"'
    planner = FakeProvider(script=[line + "\n", retry + '\ndone "typed"\n'])
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)

    async def run():
        async with client("background", platform="linux", capture="app", target_app="FixtureApp") as (ws, _):
            await send(ws, "ax.elements", **payload(dict(FIELD, role="field", title="Search")))
            await send(ws, "input.text.append", text="Put hello in the search field")
            task = await until(ws, "task.updated", state="active")
            (first,) = (await until(ws, "computer.commands"))["cmds"]
            assert first["line"] == line and first["mode"] == "background"
            await refuse(ws, first, refusal)

            (typed,) = (await until(ws, "computer.commands"))["cmds"]
            assert typed["line"] == retry and typed["mode"] == "background"
            assert typed["element"] == {"table": "t1", "n": 1}
            await frame(ws, 18, 2.0, "red", captured=1.5)
            await ack(ws, typed)
            (done,) = (await until(ws, "computer.commands"))["cmds"]
            assert done["line"] == 'done "typed"'
            await ack(ws, done)
            await until(ws, "task.updated", task_id=task["task_id"], state="done")

    asyncio.run(run())
    assert len(planner.calls) == 2
    context = planner.calls[1]["messages"][-1].content
    reason = refusal.partition(":")[0]
    _, marker, recovery = context.partition(f"{line} did not run ({reason})")
    assert marker and "type #N" in recovery
    assert misleading not in context
