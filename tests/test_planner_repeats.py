"""Repeat detection also applies to failed completion checks and app sessions (#95)."""

import asyncio

import pytest

from freefall.config import Config
from freefall.decide.fake import FakeDecider
from freefall.providers.fake import FakeProvider
from freefall.server.session import Session
from freefall.types import Frame
from test_brain import _clicks, _live, _screen_moves_after_each_action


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


def test_period2_alternating_click_loop_warns_and_stops_instead_of_spinning():
    # Mirrors real WPS failure where two clicks alternate (`A -> B -> A -> B -> A`) while
    # subtle hover/focus changes keep bumping frame.changed.
    scripts = [
        "click 247 164 left\n",
        "click 325 327 left\n",
        "click 247 164 left\n",
        "click 325 327 left\n",
        "click 247 164 left\n",
        "click 325 327 left\n",
    ]
    brain, provider, backend, _ = _live(scripts, max_turns=8)
    _screen_moves_after_each_action(brain)
    result = asyncio.run(brain.run("新建一个 Word 文档"))
    assert result.status == "stuck"
    assert result.turns == 5
    assert _clicks(backend) == 4  # 5th turn's repeated A is skipped before posting
    assert "alternating loop" in result.error and "click 247 164 left" in result.error
    # Turn 5 receives corrective warning feedback after Turn 4 completed A->B->A->B.
    t5_ctx = provider.calls[4]["messages"][-1].content
    assert "alternating between the same two actions" in t5_ctx
    assert "inspect X Y W H" in t5_ctx


def test_breaking_period2_loop_after_warning_succeeds():
    scripts = [
        "click 247 164 left\n",
        "click 325 327 left\n",
        "click 247 164 left\n",
        "click 325 327 left\n",
        "click 500 240 left\n",
        'done "created document"\n',
    ]
    brain, _, backend, _ = _live(
        scripts,
        decider=FakeDecider({"risk": 0, "step_done": 0.9}),
        early_done_threshold=None,
        max_turns=8,
    )
    _screen_moves_after_each_action(brain)
    result = asyncio.run(brain.run("新建一个 Word 文档"))
    assert result.status == "done"
    assert _clicks(backend) == 5


def test_period2_jittered_clicks_and_redacted_labels_stop_cleanly():
    # Small 1-4 unit coordinate jitter between cycles still counts as the same alternating loop.
    scripts = [
        "click 247 164 left\n",
        "click 325 327 left\n",
        "click 249 165 left\n",
        "click 324 328 left\n",
        "click 246 163 left\n",
    ]
    brain, provider, backend, _ = _live(scripts, max_turns=7)
    _screen_moves_after_each_action(brain)
    result = asyncio.run(brain.run("新建一个 Word 文档"))
    assert result.status == "stuck"
    assert result.turns == 5
    assert _clicks(backend) == 4
    assert "alternating loop" in result.error

    # Alternating `type` + `click` redacts typed text in BOTH warning feedback and stuck error.
    typed_scripts = [
        'type "my-secret-value"\n',
        "click 325 327 left\n",
        'type "my-secret-value"\n',
        "click 325 327 left\n",
        'type "my-secret-value"\n',
    ]
    brain2, provider2, _, _ = _live(typed_scripts, max_turns=7)
    _screen_moves_after_each_action(brain2)
    result2 = asyncio.run(brain2.run("fill the form"))
    assert result2.status == "stuck" and result2.turns == 5
    assert "type [redacted]" in result2.error and "my-secret-value" not in result2.error
    t5_ctx = provider2.calls[4]["messages"][-1].content
    fb_lines = [ln for ln in t5_ctx.splitlines() if "alternating between" in ln]
    assert len(fb_lines) == 1
    assert "type [redacted]" in fb_lines[0] and "my-secret-value" not in fb_lines[0]


def test_already_open_frontmost_period2_loop_uses_readable_label_and_no_false_stuck():
    # Alternating `open "Notepad"` (already open & frontmost) <-> `click 100 100` warns with
    # human-readable `open "Notepad"` (never internal `open:notepad`) and stops on turn 5.
    scripts = [
        'open "Notepad"\n',
        "click 100 100 left\n",
        'open "Notepad"\n',
        "click 100 100 left\n",
        'open "Notepad"\n',
    ]
    brain, provider, _, _ = _live(scripts, max_turns=7)
    brain.frontmost_app = lambda: "Notepad"
    _screen_moves_after_each_action(brain)
    result = asyncio.run(brain.run("edit note"))
    assert result.status == "stuck" and result.turns == 5
    t5_ctx = provider.calls[4]["messages"][-1].content
    assert 'open "Notepad"' in t5_ctx and "open:notepad" not in t5_ctx

    # Switching from repeated clicks (period-1 streak=1) to an already-open `open "Notepad"`
    # on turn 3 must NOT falsely mark turn 3 as a third repeat of the clicks.
    switch_scripts = [
        'open "Notepad"\n',
        "click 10 10 left\n",
        "click 10 10 left\n",
        'open "Notepad"\n',
        'done "finished"\n',
    ]
    brain2, _, _, _ = _live(
        switch_scripts,
        decider=FakeDecider({"risk": 0, "step_done": 0.9}),
        early_done_threshold=None,
        max_turns=6,
    )
    brain2.frontmost_app = lambda: "Notepad"
    result2 = asyncio.run(brain2.run("edit note"))
    assert result2.status == "done"
