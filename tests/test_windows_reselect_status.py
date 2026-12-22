"""After selecting a second field, a failed insert must stop only the new task."""

import asyncio
import json

from freefall.providers.fake import FakeProvider

from brain_host import as_brain_host
from test_elements import FIELD, H, W, client, payload
from test_server import frame, send, until


def test_windows_second_field_refusal_stops_only_the_new_task(monkeypatch):
    as_brain_host(monkeypatch, "windows")
    planner = FakeProvider(script=['type #1 "blue"\npress enter\n', 'type #2 "blue"\npress enter\n'])
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)

    async def run():
        async with client(platform="windows", decider="fake") as (ws, session):
            title = "Fill the search field"
            old = session.tasks.add(title)
            session.tasks.note("Earlier result", old.id)
            session.tasks.done(old.id)
            saved = await session.call("task_status", id=old.id)
            assert saved["task_id"] == old.id and saved["title"] == title
            assert saved["outcome"] == "completed" and saved["notes"] == ["Earlier result"]

            first = dict(FIELD, role="field")
            second = dict(first, n=2, id="other-field", placeholder="Other field", y=40)
            await send(ws, "ax.elements", **payload(first, second))
            await send(ws, "input.text.append", text=title)
            current = (await until(ws, "task.updated", state="active"))["task_id"]
            assert current != old.id

            commands = []
            async with asyncio.timeout(5):
                while True:
                    event = json.loads(await ws.recv())
                    data = event["data"]
                    if event["type"] == "task.updated" and data["task_id"] == current and data["state"] != "active":
                        assert data["state"] == "stopped"
                        break
                    if event["type"] != "computer.commands":
                        continue
                    (cmd,) = data["cmds"]
                    commands.append((cmd["line"], cmd.get("element"), cmd["frame_seq"]))
                    if len(commands) == 1:
                        await ws.send(frame(18, "red"))
                        await send(ws, "ax.elements", table="t1", frame_seq=18, frame=[W, H], unchanged=True)
                        error = "bad_command: element takes no text"
                    else:
                        error = "bad_command: the field is read-only"
                    await send(
                        ws, "computer.command.results", results=[dict(cmd_id=cmd["cmd_id"], ok=False, error=error)]
                    )

            # Both turns queued Return. Neither may reach the client.
            assert commands == [
                ('type #1 "blue"', {"table": "t1", "n": 1}, 17),
                ('type #2 "blue"', {"table": "t1", "n": 2}, 18),
            ]
            assert len(planner.calls) == 2
            assert not session.acted and not session.action_times
            stopped = await session.call("task_status", id=current)
            assert stopped["task_id"] == current and stopped["title"] == title
            assert stopped["state"] == stopped["outcome"] == "stopped"
            assert "Earlier result" not in stopped["notes"]
            assert await session.call("task_status", id=old.id) == saved
            listing = await session.call("tasks")
            assert len(listing) == 2
            assert {t["task_id"]: t for t in listing} == {old.id: saved, current: stopped}

    asyncio.run(run())
