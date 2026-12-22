"""Checked Live clicks use fresh, synthetic frames; no real screen or input."""

from contextlib import contextmanager
from io import BytesIO
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock

from PIL import Image

from freefall.live.agent import LiveAgent
from freefall.live.fake import FakeLiveBackend
from freefall.types import Frame


def sample():
    image = BytesIO()
    Image.new("RGB", (64, 64), "white").save(image, format="JPEG")
    return image.getvalue()


def fixture(*probabilities, present=True):
    before = Frame(sample(), 64, 64, 2.0, seq=1)
    after = Frame(before.jpeg, 64, 64, 4.0, seq=2)
    current = before
    changed = False
    timeout = False

    @contextmanager
    def turn():
        yield True

    async def act(lines):
        nonlocal current
        current = after
        return [f"{lines[0]} (ok)"]

    async def wait_for(predicate, timeout=0):
        if ring.no_after and current is after:
            return None
        return current if predicate(current) else None

    ring = SimpleNamespace(
        wait_for=wait_for,
        newest=lambda: current,
        changed_after=lambda _: after if ring.layout_changed else None,
        layout_changed=changed,
        no_after=timeout,
    )
    session = SimpleNamespace(
        ring=ring,
        mode="drive",
        live_act=AsyncMock(side_effect=act),
        live_turn=turn,
        frame_hold=lambda frame=None: None,
        clock=SimpleNamespace(now=lambda: 1.5 if current is before else 3.0),
    )
    resolver = SimpleNamespace(find=AsyncMock(return_value=SimpleNamespace(x=22, y=23) if present else None))
    decider = SimpleNamespace(decide=AsyncMock(side_effect=[[SimpleNamespace(probability=p)] for p in probabilities]))
    return LiveAgent(session, FakeLiveBackend(), resolver, decider), session, decider


class TestCheckedClick(IsolatedAsyncioTestCase):
    async def test_checks_target_and_outcome_on_different_frames(self):
        agent, session, decider = fixture(0.98, 0.02, 0.96)
        result = await agent.tool_act(['click @"Apply"'], expected="Preview panel opens")
        self.assertEqual(result, {"ok": True, "ran": True, "verified": True})
        session.live_act.assert_awaited_once_with(["click 22 23"])
        frames = [call.kwargs["images"][0] for call in decider.decide.await_args_list]
        self.assertEqual([f.seq for f in frames], [1, 1, 2])
        self.assertNotEqual(frames[0].jpeg, frames[1].jpeg)

    async def test_batched_or_unnamed_clicks_do_not_run(self):
        for lines in (['click @"Apply"', 'click @"OK"'], ["click 22 23"], ["click @t1"]):
            agent, session, _ = fixture()
            self.assertFalse((await agent.tool_act(lines, expected="New panel visible"))["ok"])
            session.live_act.assert_not_awaited()

    async def test_changed_layout_or_uncertain_target_does_not_run(self):
        agent, session, _ = fixture(0.60)
        self.assertFalse((await agent.tool_act(['click @"Apply"'], expected="Panel opens"))["ok"])
        session.live_act.assert_not_awaited()
        agent, session, _ = fixture(0.99, 0.01)
        session.ring.layout_changed = True
        self.assertFalse((await agent.tool_act(['click @"Apply"'], expected="Panel opens"))["ok"])
        session.live_act.assert_not_awaited()

    async def test_missing_post_click_frame_prevents_retry(self):
        agent, session, _ = fixture(0.98, 0.02, 0.96)
        session.ring.no_after = True
        result = await agent.tool_act(['click @"Apply"'], expected="Preview panel opens")
        self.assertTrue(result["ran"])
        self.assertFalse(result["verified"])
        self.assertFalse((await agent.tool_act(['click @"Apply"']))["ok"])
        session.ring.no_after = False
        self.assertTrue((await agent.tool_check())["verified"])
        session.live_act.assert_awaited_once()

    async def test_missing_target_never_runs(self):
        agent, session, _ = fixture(present=False)
        self.assertFalse((await agent.tool_act(['click @"Apply"'], expected="Panel opens"))["ok"])
        session.live_act.assert_not_awaited()

    async def test_checked_click_never_executes_in_dry_run(self):
        agent, session, _ = fixture()
        session.mode = "dry-run"
        self.assertFalse((await agent.tool_act(['click @"Apply"'], expected="Panel opens"))["ok"])
        session.live_act.assert_not_awaited()
