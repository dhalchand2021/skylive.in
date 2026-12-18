"""Linux Background can act on listed controls, but cannot type or press bare keys."""

import asyncio

import pytest

from brain_host import as_brain_host
from freefall.providers.fake import FakeProvider
from test_elements import FIELD, SEARCH, payload
from test_server import ack, client, send, until
from test_settle_race import frame


@pytest.mark.parametrize(
    "text, line, number",
    [("type hello", 'type #1 "hello"', 1), ("next tab", "press #2", 2)],
)
def test_linux_background_uses_the_bound_app_table_for_instant_commands(monkeypatch, text, line, number):
    as_brain_host(monkeypatch, "linux")
    # Exercise the host fallback as well as an explicitly named Linux client.
    session = {"platform": "linux"} if number == 1 else {}
    planner = FakeProvider(script=f'{line}\ndone "ok"\n')
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)

    async def run():
        async with client("background", capture="app", target_app="FixtureApp", **session) as (ws, _):
            next_tab = dict(SEARCH, title="Next tab", id="next-tab")
            await send(ws, "ax.elements", **payload(FIELD, next_tab, table="tabs"))
            await send(ws, "input.text.append", text=text)
            task = await until(ws, "task.updated", state="active")

            (cmd,) = (await until(ws, "computer.commands"))["cmds"]
            assert cmd["line"] == line and cmd["mode"] == "background"
            assert cmd["element"] == {"table": "tabs", "n": number}
            assert cmd["frame_seq"] == 17
            context = planner.calls[0]["messages"][-1].content
            assert f"Task: {text}" in context.splitlines()
            assert '#1 textfield "Search"' in context and '#2 button "Next tab"' in context

            # The next frame shows the result of the input posted at t=1 (ack).
            await frame(ws, 18, 2.0, "red", captured=1.5)
            await ack(ws, cmd)
            (done,) = (await until(ws, "computer.commands"))["cmds"]
            assert done["line"] == 'done "ok"'
            await ack(ws, done)
            await until(ws, "task.updated", task_id=task["task_id"], state="done")

    asyncio.run(run())
