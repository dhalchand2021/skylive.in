"""Repeat detection also applies to failed completion checks and app sessions (#95)."""

import asyncio

import pytest

from freefall.config import Config
from freefall.decide.fake import FakeDecider
from freefall.elements import ElementTable
from freefall.providers.fake import FakeProvider
from freefall.server.session import Session
from freefall.types import Frame
from test_brain import DISPLAY, _clicks, _live, _screen_moves_after_each_action


@pytest.mark.parametrize("limit", [3, 6])
def test_a_failed_done_check_does_not_reset_repeated_clicks(limit):
    brain, provider, backend, _ = _live('click 746 519\ndone "opened"\n', max_turns=limit)
    result = asyncio.run(brain.run("open the video"))
    assert result.status == "stuck" and result.turns == 3
    assert _clicks(backend) == 2 and len(provider.calls) == 3
    assert "click 746 519" in result.error
    feedback = provider.calls[2]["messages"][1].content
    # The click changed nothing, so done was refused before the verifier (public #624).
    assert "changed nothing on screen" in feedback and "exactly the same actions" in feedback


def test_a_failed_verifier_check_does_not_reset_repeated_actions():
    """Typing is outside the no-change check: the verifier refuses the done."""
    brain, provider, backend, _ = _live('type "video"\ndone "opened"\n', max_turns=6)
    result = asyncio.run(brain.run("open the video"))
    assert result.status == "stuck" and result.turns == 3 and len(provider.calls) == 3
    feedback = provider.calls[2]["messages"][1].content
    assert "Verifier thinks" in feedback and "exactly the same actions" in feedback


def test_shorter_third_attempt_reports_only_the_skipped_prefix():
    pair = "click 1 1\nclick 20 20\n"
    brain, _, backend, _ = _live([pair, pair, "click 1 1\n"])
    result = asyncio.run(brain.run("select"))
    assert result.status == "stuck" and _clicks(backend) == 4
    assert "third attempt" in result.error and "click 1 1" in result.error and "click 20 20" not in result.error


def test_retries_with_a_changed_screen_can_make_progress():
    brain, _, backend, _ = _live('click 746 519\ndone "finished"\n', max_turns=4)
    _screen_moves_after_each_action(brain)
    result = asyncio.run(brain.run("finish the setup wizard"))
    assert result.status == "unverified" and _clicks(backend) == 4


def test_a_failed_done_check_does_not_settle_twice():
    brain, _, _, _ = _live('click 746 519\ndone "opened"\n', max_turns=2)
    calls = []

    async def settle():
        calls.append(True)

    brain._settle = settle
    result = asyncio.run(brain.run("open the video"))
    assert result.status == "unverified" and len(calls) == 2


@pytest.mark.parametrize("verb", ["type", "write"])
def test_stuck_error_omits_typed_text(verb):
    # Regression suggested by @5aranx in #274. Keep comparison on the original lines.
    brain, _, _, _ = _live(f'click 1 1\n{verb} "sample message"\n')
    result = asyncio.run(brain.run("fill the box"))
    assert result.status == "stuck" and "click 1 1" in result.error
    assert "type [redacted]" in result.error and "sample message" not in result.error


def test_different_text_after_two_attempts_is_still_a_new_action():
    brain, _, backend, _ = _live(['type "one"\n', 'type "one"\n', 'type "two"\n'], max_turns=3)
    asyncio.run(brain.run("fill the box"))
    assert [e.text for e in backend.posted if e.kind == "unicode"] == ["one", "one", "two"]


@pytest.mark.parametrize("rest", ["", 'click 30 10\ndone "selected"\n'])
def test_app_skips_just_the_repeated_line_and_finishes_the_check(rest):
    async def run():
        s = Session(Config(provider="fake", decider="fake"))
        s.local = False
        s.ring.push(Frame(b"test", 80, 60, 0))
        sent, started, finished = [], [], []

        async def emit(kind, **data):
            if kind == "computer.safety.started":
                started.append(data["cmd_id"])
            if kind == "computer.safety.finished":
                finished.append((data["cmd_id"], data["outcome"]))

        async def request(key, kind, timeout, *, cmds):
            sent.append(cmds[0]["line"])
            return {"ok": True}

        s.emit, s.request = emit, request
        try:
            click = "click 1 1\n"
            brain = s.brain(model=FakeProvider(script=[click, click, click + rest]))
            result = await brain.run("select the button")
            assert result.status == ("done" if rest else "stuck")
            assert sent == ["click 1 1", "click 1 1", *rest.splitlines()]
            assert [cmd_id for cmd_id, _ in finished] == started
            assert finished[2][1] == "block"
            assert not brain.killswitch.stopped
        finally:
            await s.close()

    asyncio.run(run())


def test_repeated_click_and_type_pair_is_skipped_even_when_screen_changes():
    script = [
        'click 768 626\ntype "same"\n',
        'click 768 626\ntype "same"\n',
        'done "typed once"\n',
    ]
    brain, provider, backend, _ = _live(
        script,
        decider=FakeDecider({"risk": 0, "step_done": 0.9}),
        early_done_threshold=None,
        max_turns=4,
    )
    _screen_moves_after_each_action(brain)
    result = asyncio.run(brain.run("type once"))
    assert result.status == "done"
    assert [e.text for e in backend.posted if e.kind == "unicode"] == ["same"]
    assert any("already typed" in c["messages"][1].content for c in provider.calls)


def test_same_text_in_two_different_fields_is_not_skipped():
    script = [
        'click 100 100\ntype "same"\n',
        'click 200 200\ntype "same"\n',
        'done "filled"\n',
    ]
    brain, provider, backend, _ = _live(
        script,
        decider=FakeDecider({"risk": 0, "step_done": 0.9}),
        early_done_threshold=None,
        max_turns=4,
    )
    _screen_moves_after_each_action(brain)
    result = asyncio.run(brain.run("fill both fields"))
    assert result.status == "done"
    assert [e.text for e in backend.posted if e.kind == "unicode"] == ["same", "same"]


def test_repeated_tab_and_type_is_not_skipped_because_tab_can_reach_the_next_field():
    script = [
        'press tab\ntype "sample"\n',
        'press tab\ntype "sample"\n',
        'done "filled both fields"\n',
    ]
    brain, _, backend, _ = _live(
        script,
        decider=FakeDecider({"risk": 0, "step_done": 0.9}),
        early_done_threshold=None,
        max_turns=4,
    )
    _screen_moves_after_each_action(brain)
    result = asyncio.run(brain.run("fill both fields"))
    assert result.status == "done"
    assert [e.text for e in backend.posted if e.kind == "unicode"] == ["sample", "sample"]


def test_repeated_select_delete_type_is_not_skipped_because_delete_clears_the_field():
    script = [
        'press cmd+a\npress delete\ntype "sample"\n',
        'press cmd+a\npress delete\ntype "sample"\n',
        'done "replaced both"\n',
    ]
    brain, _, backend, _ = _live(
        script,
        decider=FakeDecider({"risk": 0, "step_done": 0.9}),
        early_done_threshold=None,
        max_turns=4,
    )
    _screen_moves_after_each_action(brain)
    result = asyncio.run(brain.run("replace both fields"))
    assert result.status == "done"
    assert [e.text for e in backend.posted if e.kind == "unicode"] == ["sample", "sample"]


def test_same_click_coordinates_on_a_new_ax_target_do_not_suppress_typing():
    script = [
        'click 120 120\ntype "same"\n',
        'click 120 120\ntype "same"\n',
        'done "filled both pages"\n',
    ]
    brain, _, backend, _ = _live(
        script,
        decider=FakeDecider({"risk": 0, "step_done": 0.9}),
        early_done_threshold=None,
        max_turns=4,
    )

    def field(_title):
        return ElementTable(
            "t",
            0,
            1280,
            831,
            {
                1: {"x": 100, "y": 100, "w": 80, "h": 40, "role": "AXTextField", "title": _title},
            },
        )

    class Tables:
        current = field("First field")

        async def wait_for(self, _seq, _width, _height):
            return self.current

        def for_frame(self, _width, _height):
            return self.current

    tables = Tables()
    brain.elements = tables
    run = brain.executor.execute
    swapped = False

    async def execute(cmd, frame):
        nonlocal swapped
        res = await run(cmd, frame)
        brain.ring.push(
            Frame(b"\xff\xd8moved" + bytes([brain.ring.seq]), 1280, 831, brain.ring.newest().t, display=DISPLAY)
        )
        if cmd.verb == "type" and not swapped:
            swapped = True
            tables.current = field("Second field")
        return res

    brain.executor.execute = execute
    result = asyncio.run(brain.run("fill the next page"))
    assert result.status == "done"
    assert [e.text for e in backend.posted if e.kind == "unicode"] == ["same", "same"]
