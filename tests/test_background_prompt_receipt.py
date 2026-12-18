"""A Background click can be acknowledged without changing the visible window."""

import asyncio
import json
from types import SimpleNamespace

from brain_host import as_brain_host
from freefall.config import Config
from freefall.providers.fake import FakeProvider
from freefall.server.session import HEADER, Session
from test_server import ack, frame, send


def test_background_receipt_does_not_override_no_change_feedback(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    click = "click 10 10"
    first = frame()
    turns = []

    class Planner(FakeProvider):
        async def stream(self, messages, *, images, **kwargs):
            turns.append((images[-1], messages[-1].content))
            yield click + "\n" if len(turns) == 1 else 'done "checked"\n'

    async def run():
        async def reply(raw):
            event = json.loads(raw)
            if event["type"] != "computer.commands":
                return
            (cmd,) = event["data"]["cmds"]
            await ack(client, cmd)
            if cmd["line"] == click:
                # ack posts at 1.0. Deliver the same pixels captured later, before the planner resumes.
                session.media(HEADER.pack(1, 1.2, 18) + first[HEADER.size :])
                await send(client, "media.frame.meta", seq=18, captured=1.1)

        cfg = Config(provider="fake", decider="fake", app_notes=False, app_response_timeout_s=0, max_turns=2)
        session = Session(cfg, ws=SimpleNamespace(send=reply))
        client = SimpleNamespace(send=session.receive)
        try:
            await session.create(
                dict(mode="background", modes=["background"], platform="macos", target_app="FixtureApp")
            )
            session.media(first)
            await session.brain(planning=True, model=Planner()).run("Check the panel")
        finally:
            await session.close()

    asyncio.run(run())
    (before, _), (after, context) = turns
    assert (before.seq, after.seq) == (17, 18)
    assert after.jpeg == before.jpeg
    assert f"Confirmed commands: {click} (ok)" in context
    assert any(
        line.startswith("Feedback:") and f"No visible screen change after {click}" in line
        for line in context.splitlines()
    )
    assert "(ok) says the command was sent, not that it worked" in context
    assert "and no Feedback line reports a problem" in context
    assert "a Feedback line always comes before" in context
    assert "visible, check the result on the screenshot" in context
