"""_settle and the frame that beats the acknowledgement (docs/perf.md, "Two-tier safety check").

A client's next frame can reach the brain before the acknowledgement of the
input it shows. That frame differs from the one before, the next one does
not, and a settle that only counts frames arriving after the acknowledgement
waited its whole timeout. Frames now say when they were captured (meta
`captured`, the client clock, like the ack's `at`): one captured after the
input counts however early it arrives, one captured before never counts.

No TCP, model or OS input: real WebSocket frames against a fake planner.
"""

import asyncio
import time
from io import BytesIO

from PIL import Image

from brain_host import as_brain_host
from freefall.act.executor import ExecResult
from freefall.capture.ring import META_GRACE_S, FrameRing, shows_after
from freefall.decide.fake import FakeDecider
from freefall.providers.fake import FakeProvider
from freefall.server.session import HEADER
from freefall.types import Frame
from test_server import client, send, until

TIMEOUT = 1.5


def jpeg(color):
    buf = BytesIO()
    Image.new("RGB", (128, 96), color).save(buf, "JPEG")
    return buf.getvalue()


async def frame(ws, seq, ts, color, captured=None, meta_delay=0.0):
    await ws.send(HEADER.pack(1, ts, seq) + jpeg(color))
    await asyncio.sleep(meta_delay)  # clients send the JPEG, then its metadata
    extra = {} if captured is None else {"captured": captured}
    await send(ws, "media.frame.meta", seq=seq, display=7, **extra)


def click_then_done(monkeypatch):
    class Planner(FakeProvider):
        async def stream(self, *a, **kw):
            for line in ("click 10 10", 'done "clicked"'):
                yield line + "\n"

    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: Planner())
    monkeypatch.setattr(
        "freefall.server.session.get_decider",
        lambda *_: FakeDecider({"step_done": 0.95, "risk": 0, "needs_replan": 0.05}),
    )


def run_click(monkeypatch, before_ack, after_ack, after_done=()):
    """Seconds from the click's acknowledgement to the task's end.
    `before_ack` / `after_ack`: frames (seq, ts, color, captured, meta_delay)
    sent around the ack, whose `at` is 1.5 on the client clock. `after_done`:
    frames sent once the done is acknowledged, while _settle is polling."""
    as_brain_host(monkeypatch, "macos")
    click_then_done(monkeypatch)
    # The planner spec below needs a key to pass the session's missing-key
    # check; click_then_done stands in for the model, so nothing is sent.
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")

    async def go():
        async with client("background", platform="macos") as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            s.cfg.app_response_timeout_s = TIMEOUT
            await send(ws, "input.text.append", text="click the button")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "click 10 10"
            for f in before_ack:
                await frame(ws, *f)
            await asyncio.sleep(0.05)  # those frames are in the ring before the ack
            await send(ws, "computer.command.results", results=[dict(cmd_id=c["cmd_id"], at=1.5, ok=True)])
            acked = time.monotonic()
            # Even a frame sent after the ack can be read before the brain's
            # dispatch resumes and stamps the ack time: let the ack land first.
            await asyncio.sleep(0.05)
            for f in after_ack:
                await frame(ws, *f)
            done = (await until(ws, "computer.commands"))["cmds"][0]
            assert done["line"] == 'done "clicked"'
            await send(ws, "computer.command.results", results=[dict(cmd_id=done["cmd_id"], at=3.5, ok=True)])
            if after_done:
                await asyncio.sleep(0.05)  # the done's ack lands and _settle starts polling
            for f in after_done:
                await frame(ws, *f)
            await until(ws, "task.updated", state="done")
            return time.monotonic() - acked

    return asyncio.run(go())


def test_heartbeat_before_ack_settles_at_once(monkeypatch):
    # The heartbeat shows the click's result (captured at 1.9, after the input
    # at 1.5) but arrives before the ack; the next frame is identical, so it
    # is not marked changed. Before the fix _settle waited all of TIMEOUT.
    elapsed = run_click(
        monkeypatch,
        before_ack=[(18, 2.0, "black", 1.9)],
        after_ack=[(19, 3.0, "black", 2.9)],
    )
    assert elapsed < TIMEOUT / 2


def test_frame_captured_before_the_input_never_settles(monkeypatch):
    # Changed and arriving after the ack, but captured (1.4) before the input
    # was posted (1.5): it cannot show the click, so _settle keeps waiting.
    elapsed = run_click(monkeypatch, before_ack=[], after_ack=[(18, 1.45, "black", 1.4)])
    assert elapsed >= TIMEOUT


def test_frame_whose_metadata_lags_its_jpeg_never_settles(monkeypatch):
    # Same frame as above, but it arrives while _settle is polling and its
    # media.frame.meta (captured 1.4, before the input) lands 20 ms after the
    # JPEG. _settle must not take the changed frame by its arrival time in
    # that gap.
    elapsed = run_click(monkeypatch, before_ack=[], after_ack=[], after_done=[(18, 1.45, "black", 1.4, 0.02)])
    assert elapsed >= TIMEOUT


def test_older_client_without_captured_keeps_the_ack_rule(monkeypatch):
    # No `captured`: only frames arriving after the ack count, as before.
    early = run_click(monkeypatch, before_ack=[(18, 2.0, "black")], after_ack=[(19, 3.0, "black")])
    assert early >= TIMEOUT
    late = run_click(monkeypatch, before_ack=[], after_ack=[(18, 2.0, "black")])
    assert late < TIMEOUT / 2


def test_shows_after_rules():
    def f(t, captured=None):
        return Frame(b"", 1, 1, t, meta={} if captured is None else {"captured": captured})

    ack_t, at = 10.0, 1.5
    assert shows_after(f(9.9, captured=1.6), ack_t, at)  # beat the ack, captured after the input
    assert not shows_after(f(10.5, captured=1.4), ack_t, at)  # late, but captured before the input
    assert shows_after(f(10.5), ack_t, at) and not shows_after(f(9.9), ack_t, at)  # no `captured`
    assert not shows_after(f(9.9, captured=1.6), ack_t, None)  # no `at`: the ack rule
    assert not shows_after(f(9.9, captured=True), ack_t, at)  # not a time


def test_ring_waits_by_capture_time():
    async def go():
        ring = FrameRing(4)
        ring.push(Frame(b"", 1, 1, 9.9, changed=True, meta={"captured": 1.6}))
        f = await ring.wait_change_after(10.0, 0.05, client_t=1.5)
        assert f is not None and f.seq == 1
        assert await ring.wait_change_after(10.0, 0.05) is None

    asyncio.run(go())


def click_then_done_brain(captured):
    """A brain whose `click; done` gets one changed frame while the click is
    in flight: it reaches the ring before the ack (session time earlier than
    the ack's), with `captured` on the client clock; the client posted the
    click at 1.5 on that clock. Returns the run's result and the planner."""
    from test_brain import _live

    brain, provider, _, _ = _live(
        ['click 746 519\ndone "submitted"\n', 'done "already submitted"\n'],
        decider=FakeDecider({"risk": 0, "step_done": 0.9}),
        early_done_threshold=None,
    )
    run = brain.executor.execute

    async def execute(cmd, frame):
        res = await run(cmd, frame)
        if cmd.verb == "click":
            arrived = brain.clock.now()
            brain.ring.push(Frame(b"\xff\xd8moved", 1280, 831, arrived, meta={"captured": captured}))
            res.posted_client_t, res.posted_t = 1.5, arrived + 0.05  # the ack lands after the frame
        return res

    brain.executor.execute = execute
    return asyncio.run(brain.run("submit the form")), provider


def test_frame_captured_after_the_click_but_before_the_ack_is_a_change_for_done():
    # #231 refuses a done whose click changed nothing. The frame that shows the
    # click beat the ack, so it is not after the ack on the session clock; on
    # the client clock (captured 1.6 vs posted 1.5, as _settle judges it) it is.
    result, provider = click_then_done_brain(captured=1.6)
    assert result.status == "done" and result.summary == "submitted" and len(provider.calls) == 1


def test_frame_captured_at_the_clicks_own_time_is_a_change_for_done():
    # A coarse client clock can stamp the change with the post time itself.
    result, provider = click_then_done_brain(captured=1.5)
    assert result.status == "done" and result.summary == "submitted" and len(provider.calls) == 1


def test_frame_captured_before_the_click_is_no_change_for_done():
    # Changed and arriving while the click was in flight, but captured (1.4)
    # before the click was posted (1.5): it cannot show the click, so the done
    # is refused and the model is told, as for a click that changed nothing.
    result, provider = click_then_done_brain(captured=1.4)
    assert len(provider.calls) == 2, result
    assert "No visible screen change after click 746 519" in provider.calls[1]["messages"][1].content
    assert result.status == "done" and result.summary == "already submitted"


def test_ring_waits_for_the_metadata_before_judging_by_arrival():
    """The JPEG lands before its media.frame.meta. A frame captured before the
    input must not settle in that gap by its arrival time."""

    async def go():
        ring = FrameRing(4)
        late = ring.push(Frame(b"", 1, 1, 10.5, changed=True))  # after the ack, no meta yet

        async def meta():
            await asyncio.sleep(0.02)
            late.meta.update(captured=1.4, meta_received=True)  # captured before the input

        task = asyncio.create_task(meta())
        assert await ring.wait_change_after(10.0, 0.2, client_t=1.5) is None
        await task

    asyncio.run(go())


def test_ring_metadata_without_captured_or_no_metadata_keeps_the_ack_rule():
    async def go():
        loop = asyncio.get_running_loop()
        ring = FrameRing(4)
        ring.push(Frame(b"", 1, 1, 10.5, changed=True, meta={"meta_received": True}))
        t0 = loop.time()
        assert await ring.wait_change_after(10.0, 1.0, client_t=1.5) is not None
        assert loop.time() - t0 < META_GRACE_S  # older client: its meta is here, no wait

        ring = FrameRing(4)
        ring.push(Frame(b"", 1, 1, 10.5, changed=True))  # a client that sends no metadata
        t0 = loop.time()
        assert await ring.wait_change_after(10.0, 1.0, client_t=1.5) is not None
        assert META_GRACE_S <= loop.time() - t0 < 0.5  # the grace, not the timeout
        t0 = loop.time()
        assert await ring.wait_change_after(10.0, 1.0) is not None  # no `at`: no wait
        assert loop.time() - t0 < META_GRACE_S

    asyncio.run(go())


def test_shows_after_a_frame_sent_before_the_input_never_counts():
    # public #2082: `captured` is never later than the frame's own ts, so a
    # frame sent before the input was captured before it, metadata or not.
    def f(t, ts, captured=None):
        meta = {"client_ts": ts} if captured is None else {"client_ts": ts, "captured": captured}
        return Frame(b"", 1, 1, t, meta=meta)

    ack_t, at = 10.0, 1.5
    assert not shows_after(f(10.5, 1.45), ack_t, at)  # sent before the input, arrived late
    assert shows_after(f(10.5, 1.5), ack_t, at)  # the input's own reading: a coarse clock
    assert shows_after(f(10.5, 1.75), ack_t, at)  # sent after: the ack rule until `captured` comes
    assert not shows_after(f(10.5, 1.75, captured=1.4), ack_t, at)
    assert shows_after(f(10.5, 1.45), ack_t, None)  # no `at`: the ack rule
    assert shows_after(f(10.5, True), ack_t, at)  # not a time


def test_ring_takes_no_frame_sent_before_the_input_even_without_metadata():
    async def go():
        ring = FrameRing(4)
        ring.push(Frame(b"", 1, 1, 10.5, changed=True, meta={"client_ts": 1.45}))  # never gets meta
        assert await ring.wait_change_after(10.0, 0.2, client_t=1.5) is None
        ring = FrameRing(4)
        ring.push(Frame(b"", 1, 1, 10.5, changed=True, meta={"client_ts": 1.5}))  # equal: not before
        assert await ring.wait_change_after(10.0, 0.2, client_t=1.5) is not None

    asyncio.run(go())


def test_ring_waits_for_late_metadata_once_the_client_sends_metadata():
    """public #2082: the metadata lags its JPEG by more than META_GRACE_S. A
    client known to send metadata is waited for, so a frame sent after the
    input but captured before it is not taken by its arrival time."""

    async def go(captured):
        loop = asyncio.get_running_loop()
        ring = FrameRing(4)
        ring.sends_meta = True
        late = ring.push(Frame(b"", 1, 1, 10.5, changed=True, meta={"client_ts": 1.75}))

        async def meta():
            await asyncio.sleep(0.15)
            late.meta.update(captured=captured, meta_received=True)
            ring.notify()

        task = asyncio.create_task(meta())
        t0 = loop.time()
        found = await ring.wait_change_after(10.0, 0.38, client_t=1.5)
        took, landed = loop.time() - t0, task.done()
        await task
        return found, took, landed

    found, _, _ = asyncio.run(go(1.4))
    assert found is None  # captured before the input
    found, took, landed = asyncio.run(go(1.6))
    # Captured after: taken only once its meta landed. Not timed from below:
    # Windows' coarse loop clock can read 140 ms for a 150 ms sleep.
    assert found is not None and landed and took < 0.38


def test_ring_without_metadata_from_the_client_keeps_the_bounded_grace():
    async def go():
        loop = asyncio.get_running_loop()
        ring = FrameRing(4)  # a client that never sent metadata
        ring.push(Frame(b"", 1, 1, 10.5, changed=True, meta={"client_ts": 1.75}))
        t0 = loop.time()
        assert await ring.wait_change_after(10.0, 1.0, client_t=1.5) is not None
        assert META_GRACE_S <= loop.time() - t0 < 0.5  # the grace, not the timeout

    asyncio.run(go())


def test_every_changed_frame_gets_its_own_grace(monkeypatch):
    """#2082: the grace was keyed by id(frame). Frame 18 starts its grace, its
    pre-input `captured` arrives, the grace ends and eight unchanged frames
    push it out. CPython can give the next frame, 27, the freed id, and with
    it 18's spent grace: the wait took 27 before its own (pre-input)
    metadata. That reuse is up to the allocator, so every frame is given the
    same id here: each changed frame must still wait its own grace."""
    import builtins

    import freefall.capture.ring as ring_module

    monkeypatch.setattr(ring_module, "id", lambda o: 1 if isinstance(o, Frame) else builtins.id(o), raising=False)

    def push(ring, seq, ts, changed=True):
        return ring.push(Frame(b"", 1, 1, 10.0 + seq / 100, changed=changed, meta={"client_ts": ts}), seq=seq)

    async def go():
        ring = FrameRing(8)  # sends_meta stays False: the grace applies
        waiter = asyncio.create_task(ring.wait_change_after(10.0, 1.0, client_t=1.5))
        await asyncio.sleep(0)
        push(ring, 18, 1.75)
        await asyncio.sleep(0.01)
        ring.latest(1)[0].meta.update(captured=1.4, meta_received=True)  # before the input
        ring.notify()
        await asyncio.sleep(META_GRACE_S + 0.01)  # 18's grace has ended
        for seq in range(19, 27):
            push(ring, seq, 1.8, changed=False)  # 18 leaves the ring
            await asyncio.sleep(0)  # the reader rescans, as between real frames
        push(ring, 27, 1.8)
        await asyncio.sleep(0.01)
        ring.latest(1)[0].meta.update(captured=1.49, meta_received=True)  # before the input too
        ring.notify()
        push(ring, 28, 1.9).meta.update(captured=1.6, meta_received=True)
        ring.notify()
        found = await waiter
        return found and found.seq

    assert asyncio.run(go()) == 28


def test_ring_keeps_the_metadata_of_changed_frames_it_dropped():
    from freefall.capture.ring import CHANGE_LOG

    ring = FrameRing(1)
    early = ring.push(Frame(b"a", 1, 1, 1.0, changed=True, meta={"client_ts": 1.45}))
    ring.push(Frame(b"a", 1, 1, 2.0, changed=False))  # pushes `early` out of the ring
    early.meta["captured"] = 1.4  # metadata that lands later still shows
    assert ring.latest(8)[0].seq == 2
    assert ring.changed_meta_after(0) == [{"client_ts": 1.45, "captured": 1.4}]
    assert ring.changed_meta_after(1) == []
    for i in range(CHANGE_LOG):  # the record is bounded too
        ring.push(Frame(b"", 1, 1, 3.0 + i, changed=True))
    assert len(ring.changed_meta_after(0)) == CHANGE_LOG and ring.changes == CHANGE_LOG + 1


def test_ring_finds_the_kept_metadata_of_a_dropped_change():
    ring = FrameRing(1)
    ring.push(Frame(b"a", 1, 1, 1.0, changed=True, meta={"client_ts": 1.75}))
    ring.push(Frame(b"a", 1, 1, 2.0, changed=False))  # unchanged frames are not kept
    assert ring.changed_meta(1) == {"client_ts": 1.75}
    assert ring.changed_meta(2) is None and ring.changed_meta(9) is None


def test_session_fills_only_a_valid_capture_time_for_a_dropped_change(monkeypatch):
    async def go():
        async with client("background", platform="macos") as (ws, s):
            s.cfg.ring_size, s.ring = 1, FrameRing(1)
            out = []
            for seq, captured in ((18, 1.4), (20, 9.0)):  # 9.0 is after the frame's own ts
                await ws.send(HEADER.pack(1, 1.75, seq) + jpeg("black" if seq == 18 else "white"))
                await ws.send(HEADER.pack(1, 1.8, seq + 1) + jpeg("black" if seq == 18 else "white"))
                await until_frame(s, seq + 1)
                await send(ws, "media.frame.meta", seq=seq, display=3, captured=captured)
                await asyncio.sleep(0.05)
                out.append(dict(s.ring.changed_meta(seq)))
            return out

    kept, bad = asyncio.run(go())
    assert kept["captured"] == 1.4 and kept["display"] != 3  # only the capture time
    assert "captured" not in bad


def test_session_marks_a_client_that_sends_metadata(monkeypatch):
    async def go():
        async with client("background", platform="macos") as (ws, s):
            s.ring.sends_meta = False  # as before this client's first metadata
            await ws.send(HEADER.pack(1, 2.0, 18) + jpeg("black"))
            await until_frame(s, 18)
            jpeg_only = s.ring.sends_meta
            await send(ws, "media.frame.meta", seq=18, display=7)
            await asyncio.sleep(0.1)
            return jpeg_only, s.ring.sends_meta

    assert asyncio.run(go()) == (False, True)


def click_then_failed_type_brain(captured, failed_at):
    """#263: `click; type; done`, where the click succeeds (posted at 1.5 on
    the client clock) and the type is posted and then fails, its ack carrying
    `failed_at` (None: no `at`, as a client error reply has). The click's one
    changed frame, captured at `captured`, reaches the ring while the type is
    in flight. Returns the run's result and the planner."""
    from test_brain import _live

    brain, provider, _, _ = _live(
        ['click 746 519\ntype "cats"\ndone "submitted"\n', 'done "already submitted"\n'],
        decider=FakeDecider({"risk": 0, "step_done": 0.9}),
        early_done_threshold=None,
    )
    brain.stops_on_refused_line = False  # as the server's brain, which recovers per line
    run = brain.executor.execute

    async def execute(cmd, frame):
        if cmd.verb == "type":
            arrived = brain.clock.now()
            brain.ring.push(Frame(b"\xff\xd8moved", 1280, 831, arrived, meta={"captured": captured}))
            return ExecResult(cmd, posted_t=arrived + 0.05, posted_client_t=failed_at, error="type failed")
        res = await run(cmd, frame)
        if cmd.verb == "click":
            res.posted_client_t = 1.5
        return res

    brain.executor.execute = execute
    return asyncio.run(brain.run("submit the form")), provider


def test_a_later_failed_command_does_not_hide_the_clicks_change():
    # Captured at 1.7: after the click (1.5), before the failed type's post
    # (2.0). Before #263 the failed type's time replaced the click's, so this
    # frame did not count and the click was reported as no change.
    result, provider = click_then_failed_type_brain(captured=1.7, failed_at=2.0)
    assert result.status == "done" and result.summary == "submitted" and len(provider.calls) == 1


def test_a_frame_captured_before_the_click_is_still_no_change_after_a_later_failure():
    # Captured at 1.4, before the click (1.5). The failed type's ack has no
    # `at`; before #263 that dropped the click's post time, so any counted
    # change passed, this one included.
    result, provider = click_then_failed_type_brain(captured=1.4, failed_at=None)
    assert len(provider.calls) == 2, result
    assert "No visible screen change after click 746 519" in provider.calls[1]["messages"][1].content
    assert result.status == "done" and result.summary == "already submitted"


def test_session_drops_a_captured_time_after_the_frame_ts(monkeypatch):
    async def go():
        async with client("background", platform="macos") as (ws, s):
            await frame(ws, 18, 2.0, "black", captured=2.5)  # later than its own ts: not trusted
            await frame(ws, 19, 3.0, "white", captured=2.9)
            await asyncio.sleep(0.1)
            return {f.seq: f.meta.get("captured") for f in s.ring.latest(4)}

    seen = asyncio.run(go())
    assert seen[18] is None and seen[19] == 2.9


def test_capture_time_that_arrives_after_the_frame_wakes_a_waiting_settle(monkeypatch):
    # Readers wake on a push, not a timer. The frame's pixels land first and
    # only its later metadata places it after the input, so that metadata
    # must wake the reader too, or it would wait for the next frame.
    async def go():
        async with client("background", platform="macos") as (ws, s):
            await ws.send(HEADER.pack(1, 2.0, 18) + jpeg("black"))
            await until_frame(s, 18)
            waiter = asyncio.create_task(s.ring.wait_change_after(1e9, 5, client_t=1.5))
            await asyncio.sleep(0.05)
            assert not waiter.done()
            start = time.monotonic()
            await send(ws, "media.frame.meta", seq=18, display=7, captured=1.9)
            found = await asyncio.wait_for(waiter, 5)
            return found and found.seq, time.monotonic() - start

    seq, took = asyncio.run(go())
    assert seq == 18 and took < 1


async def until_frame(s, seq):
    for _ in range(200):
        if any(f.seq == seq for f in s.ring.latest(4)):
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"frame {seq} never reached the ring")
