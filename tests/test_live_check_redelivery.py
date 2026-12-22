"""A pending click result cannot stand in for a different Live question."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from test_live import jpeg
from test_live_act_limit import recording_agent

from freefall.live.base import LiveEvent
from freefall.types import Frame


def test_redelivered_check_distinguishes_the_click_result_from_the_new_question():
    expected = "The preview is open"
    question = "Is the list empty?"

    async def run():
        agent, click, _, _ = recording_agent()
        click.return_value = ["click 22 23 (ok)"]
        session = agent.s
        session.mode = "drive"
        session.frame_hold = lambda frame=None: None
        session.clock.now = lambda: 1.0
        session.ring.push(Frame(jpeg(64, 64), 64, 64, 1.0))
        agent.resolver = SimpleNamespace(find=AsyncMock(return_value=SimpleNamespace(x=22, y=23)))
        # A missing post-click frame times out immediately. Use the real frame predicates.
        session.ring.wait_for = AsyncMock(
            side_effect=lambda predicate, timeout: next(filter(predicate, session.ring.latest()), None)
        )
        # The target is there. The preview is absent before the click, present after.
        # The list is not empty. A replay must not consume another verdict.
        decide = AsyncMock(side_effect=[[SimpleNamespace(probability=p)] for p in (1, 0, 1, 0)])
        agent.decider = SimpleNamespace(decide=decide)
        reply = AsyncMock()
        agent.backend.send_tool_result = reply

        async def call(key, name, **args):
            count = reply.await_count
            await agent._on_event(LiveEvent("tool_call", call_id=key, name=name, args=args))
            await asyncio.gather(*list(agent.tasks))
            assert reply.await_count == count + 1
            assert reply.await_args.args[:2] == (key, name)
            return dict(reply.await_args.args[2])

        first = await call("click", "act", lines=['click @"Apply"'], expected=expected)
        assert first.get("ran") is True and first.get("verified") is False, first
        session.ring.push(Frame(jpeg(64, 64), 64, 64, 2.0))

        pending = await call("lookup", "check", question=question)
        assert pending.get("verified") is True and pending.get("verified_condition") == expected, pending
        assert pending.get("question_answered") is False and "answer" not in pending
        assert expected in decide.await_args.args[0][0].instructions
        assert await call("lookup", "check", question=question) == pending
        assert decide.await_count == 3

        fresh = await call("fresh", "check", question=question)
        assert fresh.get("ok") and fresh.get("answer") == "no", fresh
        assert decide.await_count == 4 and decide.await_args.args[0][0].instructions == question
        click.assert_awaited_once_with(["click 22 23"])

    asyncio.run(run())
