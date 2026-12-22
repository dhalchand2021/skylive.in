"""The capture heartbeat stays off the frame's shared metadata dict.

Capture runs on its own thread and the event loop copies and serializes the
newest frame's `meta` (`dict(f.meta, crop=...)` in Live, the client payload in
the server). A key added to that dict while the loop iterates it raises
"dictionary changed size during iteration", so the heartbeat is a field.
"""

from __future__ import annotations

import asyncio
import time

from brain_host import as_brain_host
from PIL import Image

from freefall.act.executor import Executor
from freefall.act.quartz import DryRunBackend
from freefall.brain import Brain, BrainConfig
from freefall.capture.capturer import Capturer
from freefall.capture.gate import ChangeGate, downscale
from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.decide.fake import FakeDecider
from freefall.providers.fake import FakeProvider
from freefall.safety.gate import SafetyGate
from freefall.safety.killswitch import KillSwitch
from freefall.types import DisplayGeometry, Frame

DISPLAY = DisplayGeometry(1, 0, 0, 128, 96, 1.0)


class Backend:
    """A screen that does not change between grabs."""

    name = "synthetic"

    def __init__(self, colour: str = "white"):
        self.screen = Image.new("RGB", (128, 96), colour)

    def grab(self, display, max_edge):
        return downscale(self.screen, max_edge)


def make_capturer(backend=None, ring=None):
    clock = SessionClock()
    ring = ring or FrameRing()
    capturer = Capturer(
        backend or Backend(),
        DISPLAY,
        clock,
        ring,
        fps=4.0,
        max_edge=128,
        gate=ChangeGate(threshold=4.0, heartbeat_s=30.0),
    )
    return capturer, ring, clock


def test_an_unchanged_capture_records_the_heartbeat_on_the_frame_only():
    capturer, ring, _clock = make_capturer()
    kept = capturer.capture_once()
    assert kept is not None and kept.changed
    meta_before = dict(kept.meta)

    assert capturer.capture_once() is None  # the screen did not change
    assert kept.verified_t is not None
    assert kept.meta == meta_before, "the heartbeat added a key to the frame's shared meta dict"


def test_a_reader_copying_meta_never_sees_the_heartbeat_key():
    """The loop copies `meta` (dict(f.meta, crop=...)); capture must not resize
    it while that copy runs, which is what the field guarantees."""
    capturer, ring, _clock = make_capturer()
    kept = capturer.capture_once()
    capturer.capture_once()  # a heartbeat, before the copy below

    copied = dict(kept.meta, crop=[0, 0, 10, 10])
    assert "verified_t" not in copied
    assert kept.verified_t is not None


def test_the_observation_clock_uses_the_heartbeat(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    """An unchanged screen is a fresh observation: the planner's frame age is
    measured from the heartbeat, not from when the pixels were encoded."""
    clock = SessionClock()
    ring = FrameRing()
    frame = ring.push(Frame(b"\xff\xd8jpeg", 1280, 831, clock.now(), display=DISPLAY))
    frame.verified_t = frame.t + 0.4  # the gate saw the same pixels 0.4 s later
    decider = FakeDecider({"risk": 0, "step_done": 0.9})
    killswitch = KillSwitch()
    brain = Brain(
        provider=FakeProvider(script='done "ok"\n', chunk=5),
        decider=decider,
        ring=ring,
        executor=Executor(DryRunBackend(), clock, killswitch),
        gate=SafetyGate(decider, platform="macos"),
        clock=clock,
        killswitch=killswitch,
        config=BrainConfig(max_turns=1, verify_done=False),
        printer=lambda msg: None,
    )
    result = asyncio.run(brain.run("test"))
    assert result.timings, "no timing was recorded"
    assert result.timings[0].frame_t == frame.verified_t


def test_a_frame_without_a_heartbeat_keeps_its_capture_time(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    clock = SessionClock()
    ring = FrameRing()
    frame = ring.push(Frame(b"\xff\xd8jpeg", 1280, 831, clock.now(), display=DISPLAY))
    decider = FakeDecider({"risk": 0, "step_done": 0.9})
    killswitch = KillSwitch()
    brain = Brain(
        provider=FakeProvider(script='done "ok"\n', chunk=5),
        decider=decider,
        ring=ring,
        executor=Executor(DryRunBackend(), clock, killswitch),
        gate=SafetyGate(decider, platform="macos"),
        clock=clock,
        killswitch=killswitch,
        config=BrainConfig(max_turns=1, verify_done=False),
        printer=lambda msg: None,
    )
    result = asyncio.run(brain.run("test"))
    assert result.timings[0].frame_t == frame.t


def test_a_heartbeat_after_a_stop_does_not_touch_the_frame():
    """Capture can run one last grab after stop(); it must not write frame state
    the loop may already be reading."""
    capturer, ring, _clock = make_capturer()
    kept = capturer.capture_once()
    meta_before = dict(kept.meta)
    capturer.stop()
    started = time.monotonic()
    while capturer._thread is not None and time.monotonic() - started < 2.0:
        time.sleep(0.01)
    assert kept.meta == meta_before
