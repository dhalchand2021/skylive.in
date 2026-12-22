"""An MCP client can tell a question the model asked the user from a finished
task (public #1164).

A task's state reads "done" both when the run finished and when the planner
put a question to the user and stopped there: the client had to guess from the
wording of the notes. A finished task now carries `outcome` on the control
channel (freefall_tasks, freefall_task_status, and the task list in
freefall_observe); the app's own task.updated frame is unchanged.

Offline: a scripted brain object, the real Session and its in-memory task
store. No model, no screen, no client, no network.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from freefall.brain.loop import RunResult
from freefall.config import Config
from freefall.server.session import Session


def session():
    s = Session(Config(provider="fake", decider="fake"), ws=object())
    s.emit = AsyncMock()
    return s


def brain(status="done", summary="", error=None, sleep=0.0):
    """What plan() needs from a Brain, without a provider, screen or decider."""

    async def run(title):
        if sleep:
            await asyncio.sleep(sleep)
        return RunResult(status=status, summary=summary, error=error, turns=1)

    return SimpleNamespace(
        run=run,
        cfg=SimpleNamespace(guide=False, max_seconds=5),
        said=[],
        confirmed=[],
        recording=None,
    )


def updates(s):
    return [call.kwargs for call in s.emit.await_args_list if call.args == ("task.updated",)]


def run_task(s, **kw):
    """Add a task the way a planner run does and finish it with `brain(**kw)`."""

    async def go():
        t = s.tasks.add("prepare a draft")
        await s.plan(brain(**kw), t)
        return t

    return go()


def test_asked_and_done_read_the_same_state_and_differ_in_outcome():
    async def run():
        s = session()
        try:
            asked = await run_task(s, status="asked", summary="Which folder?")
            done = await run_task(s, status="done", summary="Drafted")
            asked_row = await s.call("task_status", id=asked.id)
            done_row = await s.call("task_status", id=done.id)
            # The old record is unchanged: both are done, and the question is
            # in the notes for either kind of client.
            assert asked_row["state"] == done_row["state"] == "done"
            assert asked_row["notes"] == ["Which folder?"] and done_row["notes"] == ["Drafted"]
            assert asked_row["outcome"] == "needs_input" and asked_row["outcome_reason"] == "asked"
            assert done_row["outcome"] == "completed" and done_row["outcome_reason"] == "done"
            # Nothing else was added or dropped.
            assert set(asked_row) - set(done_row) == set()
            assert set(asked_row) == {"task_id", "title", "state", "notes", "origin", "outcome", "outcome_reason"}
            # The app's frame stays as it was: state, notes, origin, no outcome.
            assert updates(s) and all("outcome" not in row for row in updates(s))
        finally:
            await s.close()

    asyncio.run(run())


@pytest.mark.parametrize("status", ["unverified", "max_turns", "stuck", "error"])
def test_every_failed_status_keeps_its_name(status):
    async def run():
        s = session()
        try:
            t = await run_task(s, status=status, summary="the model said done", error="RuntimeError: 401")
            row = await s.call("task_status", id=t.id)
            assert row["outcome"] == "stopped" and row["outcome_reason"] == status
            # Unchanged: a failed run still ends the task, marked stopped.
            assert row["state"] == "stopped"
        finally:
            await s.close()

    asyncio.run(run())


def test_a_run_that_times_out_says_so():
    async def run():
        s = session()
        try:
            t = s.tasks.add("slow")
            s.cfg.max_seconds = 0.05
            await s.plan(brain(sleep=0.5), t)
            row = await s.call("task_status", id=t.id)
            assert row["outcome"] == "stopped" and row["outcome_reason"] == "timeout"
            assert row["state"] == "stopped"
        finally:
            await s.close()

    asyncio.run(run())


def test_a_stopped_run_says_so():
    async def run():
        s = session()
        try:
            t = s.tasks.add("long task")
            s.current = t.id
            s.job = asyncio.current_task()
            await s.stop(notify=False)
            row = await s.call("task_status", id=t.id)
            assert row["outcome"] == "stopped" and row["outcome_reason"] == "stopped"
            assert row["state"] == "stopped"
        finally:
            await s.close()

    asyncio.run(run())


def test_a_running_task_has_no_outcome_yet():
    async def run():
        s = session()
        try:
            t = s.tasks.add("running")
            row = await s.call("task_status", id=t.id)
            assert row["outcome"] is None and "outcome_reason" not in row
            assert all(r["outcome"] is None for r in await s.call("tasks"))
        finally:
            await s.close()

    asyncio.run(run())


def test_a_task_finished_by_hand_keeps_no_run_outcome():
    async def run():
        s = session()
        try:
            t = s.tasks.add("first")
            await s.receive('{"type": "task.finish", "data": {"task_id": %d}}' % t.id)
            row = await s.call("task_status", id=t.id)
            assert row["state"] == "done" and row["outcome"] == "completed"
            assert "outcome_reason" not in row
            dismissed = s.tasks.add("second")
            await s.receive('{"type": "task.dismiss", "data": {"task_id": %d}}' % dismissed.id)
            row = await s.call("task_status", id=dismissed.id)
            assert row["state"] == "stopped" and row["outcome"] == "stopped"
            assert "outcome_reason" not in row
        finally:
            await s.close()

    asyncio.run(run())


def test_the_users_own_finish_clears_the_question_it_answers():
    """A run that ended on a question keeps `asked` only until the user acts on it."""

    async def run():
        s = session()
        try:
            finished = await run_task(s, status="asked", summary="Which folder?")
            row = await s.call("task_status", id=finished.id)
            assert row["outcome"] == "needs_input" and row["outcome_reason"] == "asked"
            await s.receive('{"type": "task.finish", "data": {"task_id": %d}}' % finished.id)
            row = await s.call("task_status", id=finished.id)
            assert row["state"] == "done" and row["outcome"] == "completed"
            assert "outcome_reason" not in row  # the user's answer is how it ended

            dismissed = await run_task(s, status="asked", summary="Which folder?")
            row = await s.call("task_status", id=dismissed.id)
            assert row["outcome"] == "needs_input" and row["outcome_reason"] == "asked"
            await s.receive('{"type": "task.dismiss", "data": {"task_id": %d}}' % dismissed.id)
            row = await s.call("task_status", id=dismissed.id)
            assert row["state"] == "stopped" and row["outcome"] == "stopped"
            assert "outcome_reason" not in row
        finally:
            await s.close()

    asyncio.run(run())


def test_reactivating_a_task_drops_the_last_outcome(monkeypatch):
    async def run():
        s = session()
        try:
            t = await run_task(s, status="asked", summary="Which folder?")
            row = await s.call("task_status", id=t.id)
            assert row["outcome"] == "needs_input" and row["outcome_reason"] == "asked"

            async def planned(b, task, routine=None):
                await asyncio.sleep(0.01)  # what plan() does, without a model or a screen

            monkeypatch.setattr(s, "plan", planned)
            await s.start("prepare a draft", key=t.id, user=True)
            row = await s.call("task_status", id=t.id)
            assert row["outcome"] is None and "outcome_reason" not in row
            await s.stop(notify=False)
        finally:
            await s.close()

    asyncio.run(run())


def test_the_list_and_observe_carry_the_outcome_too():
    async def run():
        s = session()
        try:
            t = await run_task(s, status="asked", summary="Which folder?")
            rows = await s.call("tasks")
            assert [row["outcome"] for row in rows if row["task_id"] == t.id] == ["needs_input"]
            assert [row["outcome_reason"] for row in rows if row["task_id"] == t.id] == ["asked"]
            # observe() lists the same records for MCP clients.
            s.ring.push(_frame(s))
            seen = await s.call("observe")
            assert [row["outcome"] for row in seen["tasks"] if row["task_id"] == t.id] == ["needs_input"]
            assert [row["outcome_reason"] for row in seen["tasks"] if row["task_id"] == t.id] == ["asked"]
        finally:
            await s.close()

    asyncio.run(run())


def _frame(s):
    from freefall.types import Frame

    return Frame(b"\xff\xd8jpeg", 64, 40, s.clock.now())
