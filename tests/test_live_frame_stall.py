"""Live ends when the client stops sending screen frames.

A client keeps a frame at least every `heartbeat_s` (2 s by default), so a ring
that gets nothing for much longer means its capture stopped: the display went
away, the capture permission was taken back, or the client is wedged. The frame
pump used to read that as "nothing changed" for ever, and once nothing had been
sent for `keepalive_s` it resent the last frame to keep the provider's idle
timer away, so Live stayed on with a screen it could no longer see and the
model kept being told the screen had not changed.
"""

import asyncio
import time
from io import BytesIO
from unittest.mock import AsyncMock

from PIL import Image

from freefall.config import Config
from freefall.live.agent import LiveAgent
from freefall.live.base import LiveEvent
from freefall.server.session import Session
from freefall.types import Frame


def jpeg(color: int = 200, size: tuple[int, int] = (64, 48)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", size, (color, color, color)).save(buf, "JPEG")
    return buf.getvalue()


def picture(step: int) -> bytes:
    """A frame that differs from the one before it, so the change gate passes."""
    buf = BytesIO()
    im = Image.new("RGB", (64, 48), (200, 200, 200))
    im.paste((0, 0, 0), (0, 0, 8, 48 - (step % 40)))
    im.save(buf, "JPEG")
    return buf.getvalue()


class RecordingBackend:
    """A Live backend that records every frame that reaches it."""

    name = "fake:stall"
    model = "stall"
    max_fps = 10.0
    audio_rate = 24000
    prefers_crops = False
    # Past `keepalive_s`: without the stall check the pump resends the last
    # frame after every idle tick to keep the provider's timer away.
    idle_s = 3600.0

    def __init__(self):
        self.frames: list[int] = []
        self.closed = 0

    async def connect(self, system, tools):
        pass

    async def send_audio(self, pcm, rate):
        pass

    async def send_frame(self, frame, note=""):
        self.frames.append(frame.seq)
        return True

    async def send_text(self, text):
        pass

    async def send_tool_result(self, call_id, name, result):
        pass

    async def events(self):
        while True:
            await asyncio.sleep(3600)
            yield LiveEvent("activity")  # pragma: no cover - only runs when cancelled

    async def close(self):
        self.closed += 1


def live(stall_s: float = 0.3, keepalive_s: float = 60.0):
    cfg = Config(provider="fake:scripted", decider="local", grounder="", live_provider="fake:fixture")
    s = Session(cfg)
    s.capabilities = {"ax.query"}
    s.emit = AsyncMock()
    backend = RecordingBackend()
    agent = LiveAgent(s, backend, None, None, keepalive_s=keepalive_s)
    agent.stall_s = stall_s  # set here, so these tests also run against the pump without the deadline
    s.live = agent
    return s, agent, backend


def states(s) -> list[dict]:
    return [c.kwargs for c in s.emit.await_args_list if c.args[0] == "live.state"]


async def wait_until(predicate, seconds: float = 3.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.02)
    return predicate()


def test_a_client_that_stops_sending_frames_ends_live():
    async def run():
        s, agent, backend = live()
        s.ring.push(Frame(jpeg(), 64, 48, s.clock.now()))
        await agent.start()
        try:
            ended = await wait_until(lambda: s.live is None)
            closed = await wait_until(lambda: backend.closed == 1)
            stopped = await wait_until(lambda: all(task.done() for task in agent.loops))
            return ended, closed, stopped, states(s), backend, agent
        finally:
            await s.live_stop()

    ended, closed, stopped, emitted, backend, agent = asyncio.run(run())
    assert ended, "Live stayed on after the client stopped sending frames"
    assert len(emitted) == 1 and emitted[0]["on"] is False
    assert emitted[0]["error"].startswith("Live screen stopped: no screen frame for")
    assert closed, "the provider was not closed"
    assert stopped, "a pump is still running"


def test_the_last_frame_is_never_resent_to_keep_the_provider_awake():
    # idle_s is far past keepalive_s, so the old pump resent the stale frame on
    # its idle tick, which read to the model as "the screen has not changed".
    async def run():
        s, agent, backend = live()
        s.ring.push(Frame(jpeg(), 64, 48, s.clock.now()))
        await agent.start()
        try:
            ended = await wait_until(lambda: s.live is None, 6.0)
            await asyncio.sleep(0.2)  # any keepalive resend would land here
            return ended, backend.frames
        finally:
            await s.live_stop()

    ended, frames = asyncio.run(run())
    assert len(frames) == 1, f"the pump sent {len(frames) - 1} stale frame(s) to keep the provider awake"
    assert ended, "Live stayed on with a stale screen"


def test_frames_that_keep_arriving_past_the_deadline_keep_live_on_then_end_once():
    """A short gap between frames is not a stall, however long it goes on; the
    shutdown comes when the frames stop, and comes once."""

    async def run():
        s, agent, backend = live(stall_s=0.3)
        await agent.start()
        try:
            for step in range(10):  # 1 s of frames every 0.1 s: three times the deadline
                s.ring.push(Frame(picture(step), 64, 48, s.clock.now()))
                await asyncio.sleep(0.1)
            while_on = (s.live is agent, [st for st in states(s) if st["on"] is False])
            ended = await wait_until(lambda: s.live is None)
            await asyncio.sleep(0.2)  # room for a second shutdown to show up
            closed = await wait_until(lambda: backend.closed == 1)
            return while_on, ended, states(s), closed
        finally:
            await s.live_stop()

    while_on, ended, emitted, closed = asyncio.run(run())
    assert while_on == (True, []), "Live ended while frames were still arriving"
    assert ended, "Live stayed on after the frames stopped"
    off = [st for st in emitted if st["on"] is False]
    assert len(off) == 1, f"{len(off)} shutdowns for one stall"
    assert closed, "the provider was not closed"


def test_a_long_hold_followed_by_a_fresh_frame_keeps_live_on():
    """The client holds frames on purpose for longer than the deadline, then
    sends a fresh one: the hold is not a stall, and the fresh frame starts the
    wait over instead of ending Live."""

    async def run():
        s, agent, backend = live(stall_s=0.2)
        s.ring.push(Frame(picture(0), 64, 48, s.clock.now()))
        s.frames_held = lambda: ("draw", 0.0)
        await agent.start()
        try:
            await asyncio.sleep(0.6)  # three deadlines, all held
            held_ok = (s.live is agent, [st for st in states(s) if st["on"] is False])
            s.frames_held = None
            s.ring.push(Frame(picture(1), 64, 48, s.clock.now()))
            await asyncio.sleep(0.1)  # the fresh frame lands before the deadline
            fresh_ok = (s.live is agent, [st for st in states(s) if st["on"] is False])
            ended = await wait_until(lambda: s.live is None)
            closed = await wait_until(lambda: backend.closed == 1)
            return held_ok, fresh_ok, ended, closed
        finally:
            await s.live_stop()

    held_ok, fresh_ok, ended, closed = asyncio.run(run())
    assert held_ok == (True, []), "a hold ended Live"
    assert fresh_ok == (True, []), "the fresh frame after the hold did not restart the wait"
    assert ended, "Live stayed on after the frames stopped"
    assert closed, "the provider was not closed"


def test_an_old_session_ending_does_not_stop_a_replacement():
    """The agent that noticed the stall may already have been replaced: it must
    not stop the new session or report it closed."""

    async def run():
        s, old, old_backend = live()
        _s, new, new_backend = live()
        s.live = new
        await old._screen_stalled()
        return s.live is new, states(s), old_backend.closed, new_backend.closed

    kept, emitted, old_closed, new_closed = asyncio.run(run())
    assert kept, "the old session stopped its replacement"
    assert [st for st in emitted if st["on"] is False] == [], "the old session reported a close"
    assert old_closed == 0 and new_closed == 0


def test_held_frames_are_not_a_stall():
    # The client holds frames (draw mode, privacy): the newest one is stale on
    # purpose and Live must not end because of it.
    async def run():
        s, agent, backend = live(stall_s=0.3)
        s.frames_held = lambda: ("draw", 0.0)
        await agent.start()
        try:
            await asyncio.sleep(0.8)
            return s.live is agent, states(s), agent.metrics.errors
        finally:
            await s.live_stop()

    still_on, emitted, errors = asyncio.run(run())
    assert still_on and [st for st in emitted if st["on"] is False] == []
    assert errors == []


def test_the_reason_carries_no_url_credential_or_proxy_password():
    async def run():
        s, agent, backend = live()
        backend.name = "custom-live:https://user:hunter2" + "@proxy.local:8443"
        await agent.start()
        try:
            ended = await wait_until(lambda: s.live is None)
            return ended, states(s)
        finally:
            await s.live_stop()

    ended, emitted = asyncio.run(run())
    assert ended, "Live stayed on after the client stopped sending frames"
    off = emitted[0]
    assert "hunter2" not in off["error"] and "hunter2" not in off["provider"]
    assert "[redacted]" in off["error"] and "[redacted]" in off["provider"]
    assert "proxy.local" in off["error"]  # the host stays readable
