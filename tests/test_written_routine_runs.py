"""Written routines run by name in a real session. No screen, input or model service."""

import asyncio
import json

import pytest

from freefall.providers.fake import FakeProvider
from freefall.tasks.written import Written, WrittenStore

from test_issue264_ptt import voiced
from test_routine_steps import BUTTON, FIELD, SEND, search
from test_routines import App
from freefall.decide.fake import FakeDecider

REVIEW = Written("check my draft", "List missing dates for {who}.")
ACT = Written("tidy up", "Press Search.", mode="act")
PLAN = search().candidate("done").payload()


class Run(App):
    """The synthetic app from test_routines, with a scripted planner and saved files."""

    def __init__(self, tmp_path, monkeypatch, *script):
        super().__init__(tmp_path)
        self.planner = FakeProvider(script=list(script) or ['done "ok"\n'])
        monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: self.planner)
        monkeypatch.setattr("freefall.server.session.get_decider", lambda *_: FakeDecider({"step_done": 1.0}))
        self.store = WrittenStore.in_data_dir(tmp_path)
        self.store.add(REVIEW)
        self.store.add(ACT)

    async def open(self, mode="background", **extra):
        # What the shipped clients send: dry-run and the one mode they run in.
        self.opened = mode
        await self.session.create(
            dict(mode=mode, modes=["dry-run", mode], target_app="FixtureApp", capabilities=["routines"], **extra)
        )
        self.frame(FIELD, BUTTON, SEND)
        return self

    async def send(self, message):
        # They also refuse a command in any other mode (ClientSession.backend(for:)).
        event = json.loads(message)
        if event["type"] == "computer.commands" and event["data"]["cmds"][0]["mode"] not in ("dry-run", self.opened):
            self.reply = {"ok": False, "error": "mode_unavailable"}
        await super().send(message)

    async def refused(self, text):
        """The error the user reads; nothing may have started."""
        before, calls = self.session.job, len(self.planner.calls)
        await self.receive("input.text.append", text=text)
        assert self.session.job is before and len(self.planner.calls) == calls
        error = self.data("error")[-1]
        assert error["code"] == "routine"
        return error["message"]

    @property
    def seen(self):
        return "\n".join(str(c) for c in self.planner.calls)


def go(tmp_path, monkeypatch, body, *script, **kwargs):
    async def run():
        client = Run(tmp_path, monkeypatch, *script)
        try:
            await body(await client.open(**kwargs))
        finally:
            await client.session.close()

    asyncio.run(run())


def test_review_runs_in_guide_and_refuses_a_click(tmp_path, monkeypatch):
    async def body(c):
        task = await c.ask("Run check my draft: who=Ana")
        assert task["state"] == "done" and task["title"] == "Run check my draft: who=Ana"
        assert "routine" not in task  # nothing to record
        assert not any(line.startswith(("click", "press", "type")) for line in c.lines)
        # Guide rules in the brain, and the client is told to post nothing.
        assert c.commands and all(cmd["mode"] == "dry-run" for cmd in c.commands)
        assert c.data("say") == [{"text": "Two dates are missing"}] and not c.data("error")
        # Dry-run clients cannot point at #N, so no element table is offered.
        assert "Guide mode" in c.seen and "#2" not in str(c.planner.calls[0])
        assert "no element table this turn" in str(c.planner.calls[1])

    # A refused line skips the rest of its turn; the answer comes next turn.
    go(tmp_path, monkeypatch, body, "click 5 5\npress #2\n", 'say "Two dates are missing"\ndone "ok"\n')


def test_planner_sees_filled_instructions(tmp_path, monkeypatch):
    async def body(c):
        await c.ask("run check my draft: who=Ana")
        assert "List missing dates for Ana." in c.seen

    go(tmp_path, monkeypatch, body)


def test_act_keeps_the_session_mode_and_confirmation(tmp_path, monkeypatch):
    async def body(c):
        c.approve = False
        await c.ask("run tidy up")
        assert len(c.data("confirm.request")) == 1
        assert "press #3" not in c.lines and c.session.mode == "background"

    go(tmp_path, monkeypatch, body, 'press #3\ndone "ok"\n')


def test_mode_returns_after_done_and_error(tmp_path, monkeypatch):
    async def body(c):
        await c.ask("run check my draft: who=Ana")
        assert c.session.mode == "background"

        async def broken(*_):
            raise RuntimeError("no model")

        monkeypatch.setattr("freefall.server.session.SessionBrain.run", broken)
        await c.ask("run check my draft: who=Ana")
        assert c.session.mode == "background"

    go(tmp_path, monkeypatch, body)


@pytest.mark.parametrize("started", [False, True])
def test_mode_returns_after_stop(tmp_path, monkeypatch, started):
    async def body(c):
        async def forever(*_):
            await asyncio.Event().wait()

        monkeypatch.setattr("freefall.server.session.SessionBrain.run", forever)
        await c.receive("input.text.append", text="run check my draft: who=Ana")
        assert c.session.mode == "guide"
        if started:
            await asyncio.sleep(0.05)
        await c.session.stop()
        assert c.session.mode == "background"

    go(tmp_path, monkeypatch, body)


def test_drive_is_not_restored_after_consent_was_withdrawn(tmp_path, monkeypatch):
    async def body(c):
        async def withdraw(*_):
            c.session.consent = False
            raise RuntimeError("stopped")

        monkeypatch.setattr("freefall.server.session.SessionBrain.run", withdraw)
        c.session.modes.add("drive")
        c.session.mode, c.session.consent = "drive", True
        await c.ask("run check my draft: who=Ana")
        assert c.session.mode == "dry-run"

    go(tmp_path, monkeypatch, body)


def test_missing_or_unknown_blank_runs_nothing(tmp_path, monkeypatch):
    async def body(c):
        assert "who" in await c.refused("run check my draft")
        assert "day" in await c.refused("run check my draft: who=Ana; day=Monday")
        assert c.session.mode == "background"

    go(tmp_path, monkeypatch, body)


def test_recorded_routine_wins(tmp_path, monkeypatch):
    async def body(c):
        await c.register(PLAN, name="tidy up")
        c.after = lambda client: client.frame(FIELD, BUTTON, SEND)
        await c.ask("run tidy up")
        assert not c.planner.calls and c.lines[0].startswith("type #1")

    go(tmp_path, monkeypatch, body)


def test_unknown_name_is_an_ordinary_request(tmp_path, monkeypatch):
    async def body(c):
        await c.ask("run the numbers")
        assert "run the numbers" in c.seen and c.session.mode == "background"

    go(tmp_path, monkeypatch, body)


def test_history_replay_and_reactivation_keep_review_only(tmp_path, monkeypatch):
    async def body(c):
        text = "run check my draft: who=Ana"
        first = await c.ask(text)
        await c.ask(text, replay=True)
        await c.receive("task.activate", task_id=first["task_id"])
        await asyncio.wait_for(c.session.job, timeout=4)
        assert not any(line.startswith("press") for line in c.lines)
        assert c.seen.count("List missing dates for Ana.") >= 3

    go(tmp_path, monkeypatch, body, *['press #2\ndone "ok"\n'] * 3)


def test_mcp_request_does_not_resolve(tmp_path, monkeypatch):
    async def body(c):
        await c.session.start("run tidy up", user=False)
        await asyncio.wait_for(c.session.job, timeout=4)
        assert "Press Search." not in c.seen

    go(tmp_path, monkeypatch, body)


@pytest.mark.parametrize("mode", ["dry-run", "background", "guide"])
def test_review_runs_in_every_session_mode(tmp_path, monkeypatch, mode):
    async def body(c):
        task = await c.ask("run check my draft: who=Ana")
        assert task["state"] == "done" and not c.data("error")
        assert c.session.mode == mode
        # An ordinary request still cannot pick a mode the client did not offer.
        if mode != "guide":
            with pytest.raises(ValueError, match="mode unavailable"):
                await c.session.start("hello", mode="guide")

    go(tmp_path, monkeypatch, body, 'say "Looks fine"\ndone "ok"\n', mode=mode)


def test_act_routine_in_guide_is_refused(tmp_path, monkeypatch):
    async def body(c):
        assert "Guide" in await c.refused("run tidy up")

    go(tmp_path, monkeypatch, body, mode="guide")


def test_private_mode_wrong_app_is_refused(tmp_path, monkeypatch):
    async def body(c):
        c.store.add(Written("mail", "Read this.", app="Mail"))
        c.store.add(Written("fixture", "Read this.", app="fixtureapp.app"))
        assert "Mail" in await c.refused("run mail")
        await c.ask("run fixture")
        assert len(c.planner.calls) == 1

    go(tmp_path, monkeypatch, body)


def test_spoken_request_runs_and_names_a_problem(tmp_path, monkeypatch):
    async def body(c):
        for said, count in (("Run check my draft.", 0), ("Run tidy up.", 1)):
            c.session.cfg.stt = f"fake:{said}"
            c.session.audio.extend(voiced(4 * 48000))
            await c.receive("input.audio.end")
            await asyncio.wait_for(c.session.transcription, timeout=4)
            if c.session.job:
                await asyncio.wait_for(c.session.job, timeout=4)
            assert len(c.planner.calls) == count
        assert [e["code"] for e in c.data("error")] == ["routine"]
        assert "who" in c.data("error")[0]["message"] and "Press Search." in c.seen

    go(tmp_path, monkeypatch, body)
