"""Resume interrupted routines (#774): acknowledged steps never repeat,
unknown outcomes stop for review, binding is checked, element steps only.
Real sessions against the synthetic app; no planner, screen or model."""

import asyncio
from contextlib import asynccontextmanager

import pytest

from freefall.decide.fake import FakeDecider
from freefall.providers.fake import FakeProvider
from freefall.tasks.resume import Checkpoint, ResumeRefused, begin, check_binding, resume_routine
from freefall.tasks.routines import Routine
from test_protocol_spec import errors
from test_routine_steps import BUTTON, FIELD, SEND, search
from test_routines import App


@asynccontextmanager
async def resume_app(tmp_path, monkeypatch, *, mode="background"):
    # A provider object exists (the brain constructor wants one) but resume
    # never streams from it: replay/resume are planner-free by construction.
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: FakeProvider(script=[]))
    monkeypatch.setattr("freefall.server.session.get_decider", lambda *_: FakeDecider({"step_done": 1.0}))
    client = App(tmp_path)
    try:
        await client.session.create(
            dict(mode=mode, modes=[mode, "dry-run"], target_app="FixtureApp", capabilities=["routines"])
        )
        client.frame(FIELD, BUTTON, SEND)
        client.after = lambda c: c.frame(FIELD, BUTTON, SEND)
        yield client
        for event in client.events:
            assert not errors(event), errors(event)
    finally:
        await client.session.close()


def routine():
    return search().candidate("done")


def test_checkpoint_round_trip_and_binding():
    cp = begin(routine(), target="FixtureApp", mode="background")
    restored = Checkpoint.read(cp.payload())
    assert restored == cp
    check_binding(restored, routine(), target="FixtureApp", mode="background")
    with pytest.raises(ResumeRefused, match="different routine"):
        other = Routine("search for Ana", "FixtureApp", routine().steps)
        check_binding(restored, other, target="FixtureApp", mode="background")
    with pytest.raises(ResumeRefused, match="not the current target"):
        check_binding(restored, routine(), target="OtherApp", mode="background")
    with pytest.raises(ResumeRefused, match="not drive"):
        check_binding(restored, routine(), target="FixtureApp", mode="drive")
    cp.pending = True
    with pytest.raises(ResumeRefused, match="outcome is unknown"):
        check_binding(cp, routine(), target="FixtureApp", mode="background")
    cp.pending = False
    cp.next_index = -1  # direct construction bypasses Checkpoint.read
    with pytest.raises(ResumeRefused, match="outside the routine"):
        check_binding(cp, routine(), target="FixtureApp", mode="background")
    with pytest.raises(ValueError):
        Checkpoint.read({"digest": "x"})


def test_resume_after_ack_skips_the_acked_step(tmp_path, monkeypatch):
    async def run():
        async with resume_app(tmp_path, monkeypatch) as client:
            plan = routine()
            cp = begin(plan, target="FixtureApp", mode="background")
            cp.next_index = 1  # step 1 (type) was acknowledged before the interruption
            saved = []
            brain = client.session.brain(planning=True)
            result = await resume_routine(brain, plan, cp, target="FixtureApp", mode="background", save=saved.append)
            assert result.status == "done"
            assert client.lines == ["press #2"]  # only the remaining step ran; no double type
            assert cp.next_index == 2 and not cp.pending
            assert saved and saved[-1].next_index == 2

    asyncio.run(run())


def test_resume_refuses_when_session_target_differs_from_caller_target(tmp_path, monkeypatch):
    # The reproduced gap: the caller copies the checkpoint's saved target
    # into `target`, so checkpoint-vs-caller binding passes — but the
    # executing Session is bound to another app. Resume must refuse before
    # resolving or dispatching any step into that Session.
    async def run():
        async with resume_app(tmp_path, monkeypatch) as client:
            plan = routine()
            cp = begin(plan, target="FixtureApp", mode="background")
            cp.next_index = 1
            client.session.target_app = "OtherApp"  # session bound elsewhere
            brain = client.session.brain(planning=True)
            with pytest.raises(ResumeRefused, match="bound to 'OtherApp'"):
                await resume_routine(brain, plan, cp, target="FixtureApp", mode="background")
            assert client.lines == []  # nothing dispatched
            assert cp.next_index == 1 and not cp.pending

    asyncio.run(run())


def test_resume_refuses_when_session_mode_differs_from_caller_mode(tmp_path, monkeypatch):
    # Same gap on mode: checkpoint/caller say background, the executing
    # Session runs dry-run. Refuse before dispatch; the matching control
    # (test_resume_after_ack_skips_the_acked_step) still runs.
    async def run():
        async with resume_app(tmp_path, monkeypatch) as client:
            plan = routine()
            cp = begin(plan, target="FixtureApp", mode="background")
            cp.next_index = 1
            client.session.mode = "dry-run"  # session in another mode
            brain = client.session.brain(planning=True)
            with pytest.raises(ResumeRefused, match="session is in dry-run mode"):
                await resume_routine(brain, plan, cp, target="FixtureApp", mode="background")
            assert client.lines == []
            assert cp.next_index == 1 and not cp.pending

    asyncio.run(run())


def test_killswitch_after_allowed_dispatch_stays_pending(tmp_path, monkeypatch):
    # Stop landing after an allowed verdict must NOT clear pending: the
    # step may already have been posted, so the next resume must refuse
    # for review instead of repeating it (#774 double-execution).
    async def run():
        async with resume_app(tmp_path, monkeypatch) as client:
            plan = routine()
            cp = begin(plan, target="FixtureApp", mode="background")
            cp.next_index = 1
            brain = client.session.brain(planning=True)
            real_dispatch = brain._dispatch

            async def dispatch_then_stop(cmd, timing, frame):
                await real_dispatch(cmd, timing, frame)
                brain.killswitch.trigger("Esc twice")

            brain._dispatch = dispatch_then_stop
            result = await resume_routine(brain, plan, cp, target="FixtureApp", mode="background")
            assert result.status == "stopped" and "outcome unknown" in result.summary
            assert cp.pending is True  # still pending: next resume refuses
            assert cp.next_index == 1
            with pytest.raises(ResumeRefused, match="outcome is unknown"):
                check_binding(cp, plan, target="FixtureApp", mode="background")

    asyncio.run(run())


def test_lost_ack_stays_pending_and_resume_refuses(tmp_path, monkeypatch):
    async def run():
        async with resume_app(tmp_path, monkeypatch) as client:
            plan = routine()
            cp = begin(plan, target="FixtureApp", mode="background")
            cp.next_index = 1
            brain = client.session.brain(planning=True)
            # The client never answers: the dispatch outcome is unknown.
            client.reply = None
            client.blocked.clear()
            task = asyncio.create_task(resume_routine(brain, plan, cp, target="FixtureApp", mode="background"))
            await asyncio.wait_for(client.blocked.wait(), timeout=4)
            assert cp.pending is True  # marked before dispatch, never advanced
            with pytest.raises(ResumeRefused, match="outcome is unknown"):
                check_binding(cp, plan, target="FixtureApp", mode="background")
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(run())


def test_resume_stops_on_plan_step_and_on_ambiguous_element(tmp_path, monkeypatch):
    async def run():
        async with resume_app(tmp_path, monkeypatch) as client:
            plan = Routine("search for Jev", "FixtureApp", plan_steps())
            cp = begin(plan, target="FixtureApp", mode="background")
            brain = client.session.brain(planning=True)
            result = await resume_routine(brain, plan, cp, target="FixtureApp", mode="background")
            assert result.status == "stopped" and "planner" in result.summary

            ambiguous = Routine("search for Jev", "FixtureApp", (plan.steps[1],))
            cp2 = begin(ambiguous, target="FixtureApp", mode="background")
            client.frame(BUTTON, dict(BUTTON, n=7))
            result = await resume_routine(brain, ambiguous, cp2, target="FixtureApp", mode="background")
            assert result.status == "stopped" and "not uniquely" in result.summary

    asyncio.run(run())


def plan_steps():
    base = routine()
    from freefall.tasks.routines import Step

    return (Step("plan"), base.steps[1])
