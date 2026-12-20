"""A planner can settle one question without changing a same-title task."""

import asyncio
import json

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from freefall.mcp import build
from freefall.providers.fake import FakeProvider
from test_routines import app


async def read_pair(client, first, second):
    listing = await client.call_tool("freefall_tasks", {})
    assert not listing.isError
    text = [json.loads(item.text) for item in listing.content]
    structured = listing.structuredContent["result"]
    records = {}
    for key in (first, second):
        status = await client.call_tool("freefall_task_status", {"id": key})
        assert not status.isError
        (item,) = status.content
        task = json.loads(item.text)
        assert task["task_id"] == key
        for rows in (text, structured):
            assert [row for row in rows if row["task_id"] == key] == [task]
        records[key] = task
    return records[first], records[second]


@pytest.mark.parametrize(
    ("finish", "other"),
    [(False, "done"), (True, "done"), (True, "say")],
    ids=["note-only", "finish", "second-question-stays-open"],
)
def test_planner_finishes_only_the_named_question(tmp_path, monkeypatch, finish, other):
    title, question, answer = "Prepare a draft", "Which folder?", "Archive selected"

    async def run():
        async with app(tmp_path, monkeypatch, enabled=False) as fixture:
            async with create_connected_server_and_client_session(build(fixture.session)) as client:
                planner = FakeProvider(script=[f'say "{question}"\n', f'{other} "{question}"\n'])
                monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)
                first = (await fixture.ask(title))["task_id"]
                second = (await fixture.ask(title))["task_id"]
                assert first != second
                asked, control = await read_pair(client, first, second)
                for task in (asked, control):
                    assert task["title"] == title and task["state"] == "done" and task["notes"] == [question]
                assert asked["outcome"] == "needs_input"
                assert control["outcome"] == ("completed" if other == "done" else "needs_input")

                if finish:
                    plan = f'task activate {first}\nnote "{answer}"\ntask done {first}\ndone "Recorded"\n'
                    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: FakeProvider(script=plan))
                    await fixture.ask(f"Use Archive for task {first} and mark it done")
                else:
                    # Append the same note without starting another run or closing the question.
                    fixture.session.tasks.note_for(first, answer)
                    await fixture.session.publish_tasks()

                updated, sibling = await read_pair(client, first, second)
                assert sibling == control
                assert updated["title"] == title and updated["state"] == "done"
                assert updated["notes"] == [question, answer]
                assert updated["outcome"] == ("completed" if finish else "needs_input")

    asyncio.run(run())
