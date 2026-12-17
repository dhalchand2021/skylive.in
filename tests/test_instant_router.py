"""Semantic instant-command router: short natural language -> Intent."""

import asyncio

import pytest

from freefall import instant, instant_router
from freefall.config import ConfigError, load_config
from freefall.decide.base import Answer


class ChoiceDecider:
    name = "fake-choice"

    def __init__(self, choice=None, *, confidence=0.9, probabilities=None, error=None, delay=0.0):
        self.choice = choice
        self.confidence = confidence
        self.probabilities = probabilities
        self.error = error
        self.delay = delay
        self.calls = []

    async def decide(self, questions, *, text="", images=(), state=None):
        self.calls.append((questions, text))
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        answer = Answer(
            questions[0].name,
            "choice",
            choice=self.choice,
            confidence=self.confidence,
            probabilities=self.probabilities,
        )
        return [answer]


def route(decider, text, **kwargs):
    return asyncio.run(instant_router.route(decider, text, **kwargs))


@pytest.mark.parametrize(
    "text, choice, expected",
    [
        ("go down a bit", "scroll_down", instant.Intent("scroll", dy=360)),
        ("move up", "scroll_up", instant.Intent("scroll", dy=-360)),
        ("go way down", "scroll_down_more", instant.Intent("scroll", dy=960)),
        ("up a lot", "scroll_up_more", instant.Intent("scroll", dy=-960)),
        ("show the next screen", "page_down", instant.Intent("scroll", pages=1.0)),
        ("previous screen", "page_up", instant.Intent("scroll", pages=-1.0)),
        ("switch tabs", "next_tab", instant.Intent("press", keys=("control", "tab"))),
        ("go to the other tab", "previous_tab", instant.Intent("press", keys=("control", "shift", "tab"))),
        ("make it bigger", "zoom_in", instant.Intent("press", keys=("cmd", "="))),
        ("make the page smaller", "zoom_out", instant.Intent("press", keys=("cmd", "-"))),
        ("take me back", "back", instant.Intent("press", keys=("cmd", "["))),
        ("go forward again", "forward", instant.Intent("press", keys=("cmd", "]"))),
        ("load it again", "reload", instant.Intent("press", keys=("cmd", "r"))),
        ("open a fresh tab", "new_tab", instant.Intent("press", keys=("cmd", "t"))),
        ("search this page", "find_on_page", instant.Intent("press", keys=("cmd", "f"))),
        ("take that back", "undo", instant.Intent("press", keys=("cmd", "z"))),
        ("click here", "click", instant.Intent("click")),
        ("click twice", "double_click", instant.Intent("click", count=2)),
        ("click with the right button", "right_click", instant.Intent("click", button="right")),
    ],
)
def test_choice_maps_to_the_same_intent_the_grammar_would_plan(text, choice, expected):
    decider = ChoiceDecider(choice)
    assert route(decider, text, platform="macos", app="Safari", pointer_known=True) == expected
    assert len(decider.calls) == 1
    assert decider.calls[0][0][0].name == "instant_intent"
    assert decider.calls[0][1] == text


def test_platform_changes_zoom_shortcut():
    decider = ChoiceDecider("zoom_in")
    assert route(decider, "make it bigger", platform="windows") == instant.Intent("press", keys=("control", "="))


def test_planner_choice_and_low_or_missing_confidence_go_to_the_planner():
    assert route(ChoiceDecider("planner"), "open settings and turn on dark mode") is None
    assert route(ChoiceDecider("scroll_down", confidence=0.4), "go down a bit") is None
    assert route(ChoiceDecider("scroll_down", confidence=None), "go down a bit") is None
    # Option probabilities alone are a confidence signal.
    decider = ChoiceDecider("scroll_down", confidence=None, probabilities={"planner": 0.1, "scroll_down": 0.9})
    assert route(decider, "go down a bit") == instant.Intent("scroll", dy=360)
    assert route(ChoiceDecider("scroll_down", confidence=0.4, probabilities={"scroll_down": 0.9}), "go down") is None
    # Unknown choice or malformed reply is ignored.
    decider = ChoiceDecider("open Safari")
    assert route(decider, "open Safari") is None


def test_browser_only_choices_need_a_browser_and_clicks_need_a_pointer():
    assert route(ChoiceDecider("back"), "take me back", app="Notes") is None
    assert route(ChoiceDecider("back"), "take me back", app=None) is None
    assert route(ChoiceDecider("back"), "take me back", app="Google Chrome") is not None
    assert route(ChoiceDecider("find_on_page"), "search this page", app="Safari") is not None
    assert route(ChoiceDecider("undo"), "take that back", app=None) is not None
    assert route(ChoiceDecider("click"), "click here", pointer_known=False) is None
    assert route(ChoiceDecider("click"), "click here", pointer_known=True) is not None


@pytest.mark.parametrize(
    "text",
    [
        "scroll down 2 pages",
        "what does this error mean?",
        "line one\nline two",
        " ".join(["word"] * 13),
        "x" * 141,
        "",
        "   ",
    ],
)
def test_long_or_obviously_multi_step_texts_never_reach_the_decider(text):
    decider = ChoiceDecider("scroll_down")
    assert route(decider, text) is None
    assert decider.calls == []


def test_short_multi_step_text_is_sent_and_planner_choice_keeps_it_out_of_instant():
    decider = ChoiceDecider("planner")
    assert route(decider, "open settings and turn on dark mode") is None
    assert len(decider.calls) == 1


def test_failure_and_timeout_go_to_the_planner():
    assert route(ChoiceDecider("scroll_down", error=RuntimeError("down")), "go down a bit") is None
    assert route(ChoiceDecider("scroll_down", delay=0.2), "go down a bit", timeout_s=0.05) is None


def test_router_config_is_validated_and_untrusted_from_cwd():
    cfg = load_config()
    assert cfg.instant_router is False
    assert cfg.instant_router_timeout_s == 0.8
    with pytest.raises(ConfigError, match="instant_router_timeout_s"):
        load_config(overrides={"instant_router_timeout_s": 0})
    with pytest.raises(ConfigError, match="instant_router_timeout_s"):
        load_config(overrides={"instant_router_timeout_s": 11})


def test_session_uses_the_router_before_starting_the_planner(monkeypatch):
    from test_instant import NoNetwork, ack, client, send, until

    NoNetwork(monkeypatch)  # raises if a planner provider is ever built
    decider = ChoiceDecider("scroll_down", confidence=0.95)
    monkeypatch.setattr("freefall.server.session.get_decider", lambda spec, cfg: decider)

    async def run():
        async with client("dry-run", instant_router=True) as (ws, s):
            await send(ws, "input.text.append", text="go down a bit")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "scroll 64 48 0 360"
            assert len(decider.calls) == 1 and decider.calls[0][1] == "go down a bit"
            await ack(ws, c)
            done = await until(ws, "task.updated", state="done")
            assert done["title"] == "go down a bit"
            await asyncio.wait_for(s.job, 1)

    asyncio.run(run())


def test_session_without_router_keeps_the_planner_path(monkeypatch):
    # With the router off, unmatched short text never asks the router decider.
    from test_instant import client, send, until

    decider = ChoiceDecider("scroll_down")
    monkeypatch.setattr("freefall.server.session.get_decider", lambda spec, cfg: decider)

    async def run():
        async with client("dry-run") as (ws, s):
            await send(ws, "input.text.append", text="go down a bit")
            await until(ws, "error")  # missing key/planner path, not an instant task
            await asyncio.wait_for(s.job, 1) if s.job is not None else None
            assert not any(t.title == "go down a bit" and t.status == "done" for t in s.tasks.list())
            assert decider.calls == []

    asyncio.run(run())
