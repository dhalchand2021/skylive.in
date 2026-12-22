"""A stop during a gate check ends the turn instead of waiting for the check.

The stream loop starts one gate assessment per line and a dispatcher that gates
and runs them; the turn waits for the dispatcher. A stop breaks out of the reply,
but the dispatcher is still inside the assessment (a risk-model call, or a
confirmation), so the run only reports stopped once that check returns.
"""

from __future__ import annotations

import asyncio

from brain_host import as_brain_host

from freefall.act.executor import Executor
from freefall.act.quartz import DryRunBackend
from freefall.brain import Brain, BrainConfig
from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.decide.fake import FakeDecider
from freefall.safety.gate import SafetyGate, Verdict
from freefall.safety.killswitch import KillSwitch
from freefall.types import DisplayGeometry, Frame

DISPLAY = DisplayGeometry(1, 0, 0, 1512, 982, 2.0)


class MidReply:
    """Streams one line, waits, then finishes: a reply a stop cuts short."""

    name = "fake"
    model = ""
    supports_images = True
    supports_audio_in = False
    timing = None

    def __init__(self) -> None:
        self.sent = asyncio.Event()
        self.release = asyncio.Event()

    async def stream(self, messages, images=None, max_tokens=None):
        yield "click 10 10\n"
        self.sent.set()
        await self.release.wait()
        yield 'done "ok"\n'


def make(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    clock = SessionClock()
    ring = FrameRing()
    ring.push(Frame(b"\xff\xd8jpeg", 1280, 831, clock.now(), display=DISPLAY))
    decider = FakeDecider({"risk": 0, "step_done": 0.9})
    killswitch = KillSwitch()
    provider = MidReply()
    brain = Brain(
        provider=provider,
        decider=decider,
        ring=ring,
        executor=Executor(DryRunBackend(), clock, killswitch),
        gate=SafetyGate(decider, platform="macos"),
        clock=clock,
        killswitch=killswitch,
        config=BrainConfig(max_turns=2, max_seconds=30, app_response_timeout_s=0.2, verify_done=False),
        printer=lambda msg: None,
    )
    return brain, provider, killswitch


def test_a_stop_during_a_gate_check_ends_the_turn(monkeypatch):
    brain, provider, killswitch = make(monkeypatch)
    assessing = asyncio.Event()
    answered = asyncio.Event()  # only the test can let the gate check finish

    async def slow_assess(*_args, **_kwargs):
        assessing.set()
        await answered.wait()  # a risk check still talking to the model
        return Verdict("allow", "test")

    async def go():
        monkeypatch.setattr(brain.gate, "assess", slow_assess)
        run = asyncio.create_task(brain.run("test"))
        await asyncio.wait_for(assessing.wait(), 5.0)  # the dispatcher is inside the gate
        killswitch.trigger("Esc pressed twice")
        provider.release.set()  # the reply goes on and the turn stops
        for _ in range(100):  # the turn ends now, not when the check returns
            if run.done():
                break
            await asyncio.sleep(0.01)
        finished = run.done()
        answered.set()  # let the check go, so a failure here leaves nothing behind
        result = await asyncio.wait_for(run, 5.0) if not finished else run.result()
        pending = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        assert finished, "the run waited for the gate check the stop had already ended"
        assert result.status == "stopped"
        assert pending == [], f"still running after the stop: {pending}"

    asyncio.run(go())
