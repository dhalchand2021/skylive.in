"""Esc twice, or a takeover, while the app holds the screen.

While the client holds screen frames the run waits for frames to flow again,
and that wait read only the hold's own deadline and the kill switch's flag. A
takeover was not read at all, and the caller turned whatever ended the wait
into a capture error, so a run the user had stopped reported "the app stopped
sending the screen" instead of stopping, and a run the user had taken over
burned its next turn on lines that were skipped as interrupted before the
takeover was ever handled.

Offline: scripted planner, fake decider, synthetic frames, dry-run backend.
"""

import asyncio

from freefall.types import Frame

from test_brain import DISPLAY, make

HELD = "frame held: focused password field has no bounds"


class Hold:
    """The client's hold on the screen, as the app reports it. `since` is the
    client's own clock: -1 is a hold that began before the frame the run has."""

    def __init__(self, since=-1.0):
        self.since = since
        self.on = True
        self.reads = 0

    def __call__(self):
        self.reads += 1
        return (HELD, self.since) if self.on else None


def planner(script, hold, **cfg):
    brain, provider, backend, _ = make(script, **{"max_turns": 2, "frames_held_max_s": 5.0, **cfg})
    brain.frames_held = hold
    return brain, provider, backend


async def started(brain, hold):
    """The run is in its wait for the screen."""
    job = asyncio.create_task(brain.run("click the Save button"))
    for _ in range(200):
        await asyncio.sleep(0.01)
        if hold.reads:
            return job
    raise AssertionError("the run never waited for the screen")


def test_esc_twice_while_the_app_holds_the_screen_stops_the_run():
    hold = Hold()
    brain, provider, backend = planner("click 10 10\n", hold)

    async def run():
        job = await started(brain, hold)
        brain.killswitch.trigger("Esc pressed twice")
        return await asyncio.wait_for(job, 3)

    result = asyncio.run(run())
    assert (result.status, result.summary) == ("stopped", "Esc pressed twice")
    assert result.error is None  # not "the app stopped sending the screen"
    assert not backend.posted and result.commands == 0


def test_a_takeover_while_the_app_holds_the_screen_is_handled_before_the_next_turn():
    hold = Hold()
    brain, provider, backend = planner('click 10 10\ndone "saved"\n', hold, verify_done=False)

    async def run():
        job = await started(brain, hold)
        brain.interrupt("user key_down")
        await asyncio.sleep(0.2)  # the recovery runs while the hold is still on
        hold.on = False
        return await asyncio.wait_for(job, 3)

    result = asyncio.run(run())
    # The first turn planned after the hold is the one that acts: the takeover
    # was handled before it, so nothing is skipped as interrupted.
    assert result.status == "done" and result.turns == 1
    assert "The user interrupted" in provider.calls[0]["messages"][1].content
    assert [e.kind for e in backend.posted] == ["mouse_move", "mouse_down", "mouse_up"]


def test_a_stop_at_the_final_frame_check_is_reported_as_stopped():
    """The wait ends on the stop while the fresh frame it wanted is already
    there: the run reports the stop, not a capture error."""
    hold = Hold()
    brain, provider, backend = planner("click 10 10\n", hold)

    async def run():
        job = await started(brain, hold)
        hold.on = False
        brain.ring.push(Frame(b"\xff\xd8jpeg", 1280, 831, brain.clock.now() + 1, display=DISPLAY))
        brain.killswitch.trigger("Esc pressed twice")
        return await asyncio.wait_for(job, 3)

    result = asyncio.run(run())
    assert (result.status, result.summary) == ("stopped", "Esc pressed twice")
    assert result.error is None


class DecidesWith:
    """A decider that does something to the run while it answers step_done:
    the app starts holding the screen, or the user stops the run."""

    def __init__(self, answers, act):
        from freefall.decide.fake import FakeDecider

        self.inner = FakeDecider(answers)
        self.act = act
        self.calls = self.inner.calls

    async def decide(self, questions, **kw):
        out = await self.inner.decide(questions, **kw)
        if any(q.name == "step_done" for q in questions):
            self.act()
        return out


def test_a_hold_that_begins_during_the_done_check_is_not_judged():
    from test_brain import make

    hold = Hold(since=0.0)
    hold.on = False  # frames flow while the turn plans
    brain, provider, backend, _ = make(
        'done "saved"\n',
        decider=DecidesWith({"risk": 0, "step_done": 0.95}, lambda: setattr(hold, "on", True)),
        max_turns=1,
        frames_held_max_s=0.2,
        verify_done=True,
        dry_run=False,
    )
    brain.frames_held = hold

    result = asyncio.run(brain.run("save the note"))
    # The verdict was about a frame from before the hold, so it is not kept.
    assert result.status == "unverified" and result.verified_p is None
    assert HELD in result.error and "not checked" in result.error


def test_a_stop_during_the_done_check_ends_the_run_as_stopped():
    from test_brain import make

    hold = Hold(since=0.0)
    hold.on = False
    box = {}
    brain, provider, backend, _ = make(
        'done "saved"\n',
        decider=DecidesWith(
            {"risk": 0, "step_done": 0.95}, lambda: box["brain"].killswitch.trigger("Esc pressed twice")
        ),
        max_turns=1,
        verify_done=True,
        dry_run=False,
    )
    brain.frames_held = hold
    box["brain"] = brain

    result = asyncio.run(brain.run("save the note"))
    # The verifier said done, but the user had stopped the run: the run says so.
    assert (result.status, result.summary) == ("stopped", "Esc pressed twice")
    assert result.error is None


def test_a_stop_while_the_done_check_waits_for_the_screen_ends_as_stopped():
    from test_brain import make

    hold = Hold()
    hold.on = False  # frames flow while the turn plans: the hold begins at the done
    brain, provider, backend, _ = make(
        'done "saved"\n', max_turns=1, frames_held_max_s=5.0, verify_done=True, dry_run=False
    )
    brain.frames_held = hold
    waiting = asyncio.Event()
    real_verify = brain._verify_done
    real_wait = brain._wait_frames
    in_verify = False  # the run also waits for frames before a turn: this test is about the check

    async def verify_done(summary):
        nonlocal in_verify
        assert provider.timing.done_at is not None, "the hold is raised only after the model sent done"
        hold.on = True
        in_verify = True
        return await real_verify(summary)

    async def wait_frames(*args, **kwargs):
        if in_verify:
            waiting.set()
        return await real_wait(*args, **kwargs)

    brain._verify_done = verify_done
    brain._wait_frames = wait_frames

    async def run():
        job = asyncio.create_task(brain.run("save the note"))
        await asyncio.wait_for(waiting.wait(), 2)  # the final verification is waiting for the frame
        assert not job.done()
        brain.killswitch.trigger("Esc pressed twice")
        return await asyncio.wait_for(job, 5)

    result = asyncio.run(run())
    assert (result.status, result.summary) == ("stopped", "Esc pressed twice")
    assert result.verified_p is None and result.error is None  # not "the app held the screen during the check"
