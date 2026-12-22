"""Live's close never waits forever on a pump.

close() cancelled the microphone, frame and event pumps and then gathered them
with no timeout. A backend whose send does not come back (a library that
swallows the cancellation, a socket stuck in its own retry) therefore held
live_stop, and with it the session's stop: Esc twice did nothing, and a client
disconnect never finished closing.

A pump now gets PUMP_CLOSE_WAIT_S to finish what it is doing and stop; one that
will not stop is left behind, the same rule session.py already applies to Live
tools.
"""

import asyncio
import time

from freefall.live.agent import PUMP_CLOSE_WAIT_S
from test_live import local_session, tone


def test_a_pump_that_ignores_the_cancellation_does_not_hold_the_stop():
    async def run():
        s, _ = local_session()
        await s.live_start()
        agent = s.live
        released = asyncio.Event()

        async def deaf(pcm, rate):
            # A send that will not come back, and that swallows the cancellation.
            try:
                await released.wait()
            except asyncio.CancelledError:
                await released.wait()

        agent.backend.send_audio = deaf
        agent.feed_audio(tone(0.1))
        await asyncio.sleep(0.05)
        try:
            await asyncio.wait_for(s.live_stop(), 6)  # a stop that waits for the pump never returns
        finally:
            released.set()
            await asyncio.sleep(0.05)
        assert s.live is None

    asyncio.run(asyncio.wait_for(run(), 12))


def test_a_normal_close_still_stops_every_pump():
    async def run():
        s, _ = local_session()
        await s.live_start()
        agent = s.live
        await s.live_stop()
        assert all(t.done() for t in agent.loops)
        assert s.live is None

    asyncio.run(asyncio.wait_for(run(), 5))


def test_a_pump_that_fails_after_the_stop_is_retrieved():
    async def run():
        seen = []
        asyncio.get_running_loop().set_exception_handler(lambda _l, ctx: seen.append(ctx.get("message")))
        s, _ = local_session()
        await s.live_start()
        agent = s.live
        released = asyncio.Event()

        async def late_failure(pcm, rate):
            try:
                await released.wait()
            except asyncio.CancelledError:
                pass
            raise ConnectionError("provider socket closed")

        agent.backend.send_audio = late_failure
        agent.feed_audio(tone(0.1))
        await asyncio.sleep(0.05)
        await asyncio.wait_for(s.live_stop(), 6)  # a stop that waits for the pump never returns
        released.set()
        await asyncio.sleep(0.1)
        assert seen == [], seen

    asyncio.run(asyncio.wait_for(run(), 12))


def test_a_blocked_pump_exits_once_its_send_returns():
    """A pump left behind by the bounded close must not keep running: when the
    send it was stuck in finally returns, the pump sees the agent closed and
    exits instead of going back for more work."""

    async def run():
        s, _ = local_session()
        await s.live_start()
        agent = s.live
        audio = agent.loops[2]
        released = asyncio.Event()

        async def deaf(pcm, rate):
            try:
                await released.wait()
            except asyncio.CancelledError:
                # Swallows the cancellation and keeps waiting, so the pump is
                # still inside its send after the stop has given up on it.
                await released.wait()

        agent.backend.send_audio = deaf
        agent.feed_audio(tone(0.1))
        await asyncio.sleep(0.05)
        await asyncio.wait_for(s.live_stop(), 6)
        assert not audio.done(), "the pump is still inside its send"
        released.set()
        await asyncio.sleep(0.05)
        assert audio.done() and not audio.cancelled(), "the pump exited on its own"

    asyncio.run(asyncio.wait_for(run(), 12))


def test_a_backend_that_never_closes_does_not_hold_the_stop():
    """The provider's close is bounded as well: a cleanup that stalls must not
    keep Esc twice (or a client disconnect) waiting."""

    async def run():
        s, _ = local_session()
        await s.live_start()
        agent = s.live
        never = asyncio.Event()

        async def stuck():
            await never.wait()

        agent.backend.close = stuck
        try:
            await asyncio.wait_for(s.live_stop(), 6)
        finally:
            never.set()
            await asyncio.sleep(0)
        assert s.live is None
        assert any(e.startswith("close: the provider did not close") for e in agent.metrics.errors)

    asyncio.run(asyncio.wait_for(run(), 12))


def test_a_backend_close_that_swallows_the_cancellation_does_not_hold_the_stop():
    """The provider close is bounded the way the pumps are, so a cleanup that
    ignores its cancellation cannot hold the stop: the close is left behind and
    named, and it still finishes on its own once it lets go."""

    async def run():
        s, _ = local_session()
        await s.live_start()
        agent = s.live
        released = asyncio.Event()
        finished = asyncio.Event()

        async def deaf():
            try:
                await released.wait()
            except asyncio.CancelledError:
                # Swallows the cancellation, the way a library that will not
                # let go does, and keeps waiting.
                await released.wait()
            finished.set()

        agent.backend.close = deaf
        started = time.monotonic()
        try:
            await asyncio.wait_for(s.live_stop(), 6)
        finally:
            took = time.monotonic() - started
            released.set()
            await asyncio.sleep(0.05)
        assert s.live is None
        assert took < PUMP_CLOSE_WAIT_S + 3, f"the stop waited {took:.2f} s for the close"
        assert any(e.startswith("close: the provider did not close") for e in agent.metrics.errors)
        assert finished.is_set(), "the close left behind never ran to its end"

    asyncio.run(asyncio.wait_for(run(), 12))


def test_a_cancelled_stop_still_reads_the_close_it_left_running():
    """A stop whose caller is cancelled while the provider is closing leaves the
    close running. Its failure is the run's, so it is collected: not a warning
    about a task nobody read, and not silence."""

    async def run():
        seen = []
        asyncio.get_running_loop().set_exception_handler(lambda _l, ctx: seen.append(ctx.get("message")))
        s, _ = local_session()
        await s.live_start()
        agent = s.live
        started = asyncio.Event()
        released = asyncio.Event()

        async def failing():
            started.set()
            await released.wait()
            raise ConnectionError("provider socket closed")

        agent.backend.close = failing
        stopping = asyncio.create_task(agent.close())
        await asyncio.wait_for(started.wait(), 2)
        stopping.cancel()
        await asyncio.gather(stopping, return_exceptions=True)
        released.set()
        await asyncio.sleep(0.1)
        assert seen == [], seen
        assert any(e.startswith("close: the provider close failed") for e in agent.metrics.errors), agent.metrics.errors

    asyncio.run(asyncio.wait_for(run(), 12))
