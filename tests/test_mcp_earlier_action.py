"""A stopped task can already have changed the app. Both MCP reads must keep that warning (#1981)."""

import asyncio
import json

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from brain_host import as_brain_host
from freefall.mcp import build
from freefall.providers.fake import FakeProvider
from test_routines import App
from test_server import frame


@pytest.mark.parametrize("clicked", [False, True], ids=["no-action", "one-click"])
def test_mcp_reads_keep_the_earlier_action_in_the_stop_note(tmp_path, monkeypatch, clicked):
    as_brain_host(monkeypatch, "windows")
    # The refused shortcut counts as a command, but never reaches the app.
    first = ["click 10 10\n"] if clicked else []
    mixed = ["press alt+tab\n", "Scroll down to see more results.\n", "The page is still loading.\n"]
    planner = FakeProvider(script=first + mixed)
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)

    async def run():
        app = App(tmp_path)
        app.approve = False
        app.session.cfg.max_turns = 8
        async with create_connected_server_and_client_session(build(app.session)) as mcp:
            await app.session.create(
                dict(mode="background", modes=["background"], platform="windows", target_app="FixtureApp")
            )
            app.session.media(frame())
            app.after = lambda client: client.session.media(frame(18, "blue"))
            final = await app.ask("Advance the fixture and finish the exercise")
            assert app.lines == (["click 10 10"] if clicked else [])
            replies = [e["data"]["results"][0] for e in app.sent if e["type"] == "computer.command.results"]
            assert [(r["cmd_id"], r["ok"]) for r in replies] == [(c["cmd_id"], True) for c in app.commands]

            key = final["task_id"]
            assert key == app.data("task.updated")[0]["task_id"]
            status = await mcp.call_tool("freefall_task_status", {"id": key})
            listing = await mcp.call_tool("freefall_tasks", {})
            assert not status.isError and not listing.isError
            task = json.loads(status.content[0].text)
            rows = [json.loads(item.text) for item in listing.content]
            assert task["task_id"] == key and rows == [task]
            assert final["state"] == task["state"] == task["outcome"] == "stopped"
            assert final["notes"] == task["notes"]
            assert app.data("error")[-1]["code"] == "stuck"
            note = task["notes"][-1]
            assert "refused" in note and "could not be read" in note
            # The CLI counts actions. The task note only says whether any ran.
            ending = "nothing ran in them, after earlier actions ran" if clicked else "so nothing ran"
            assert note.endswith(ending)

    asyncio.run(run())
