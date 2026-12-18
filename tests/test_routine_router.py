"""Semantic routine matching: natural request -> saved routine -> gated replay."""

import asyncio

import pytest

from freefall import routine_router
from freefall.config import ConfigError, load_config
from freefall.decide.base import Answer
from freefall.server.routines import catalog
from test_routine_steps import search

PLAN = search().candidate("done").payload()


def routines():
    return catalog({"routines": [{"name": "weekly report", "plan": PLAN}, {"name": "open notes", "plan": PLAN}]})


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
        q = questions[0]
        if q.kind == "predicate":
            return [Answer(q.name, q.kind, probability=1.0)]
        if q.kind == "score":
            return [Answer(q.name, q.kind, score=0.0)]
        choice = self.choice
        if choice == "routine_0":
            choice = q.options[1]
        elif choice == "routine_1":
            choice = q.options[2]
        return [
            Answer(
                q.name,
                "choice",
                choice=choice,
                confidence=self.confidence,
                probabilities=self.probabilities,
            )
        ]


def route(decider, text, **kwargs):
    return asyncio.run(routine_router.route(decider, routines(), text, **kwargs))


def test_confident_routine_choice_returns_the_matching_routine():
    decider = ChoiceDecider("routine_0")
    result = route(decider, "do my weekly report")
    assert result is not None and result.request == "search for Jev"
    assert len(decider.calls) == 1
    q, text = decider.calls[0]
    assert q[0].name == "routine_match" and q[0].kind == "choice"
    assert q[0].options == ["planner", "routine_0", "routine_1"]
    assert "weekly report" in q[0].instructions and "open notes" in q[0].instructions
    assert text == "do my weekly report"


def test_second_routine_maps_to_second_id():
    result = route(ChoiceDecider("routine_1"), "open my notes")
    assert result is not None
    assert result.target == "FixtureApp"


@pytest.mark.parametrize(
    "decider",
    [
        ChoiceDecider("planner"),
        ChoiceDecider("routine_0", confidence=0.4),
        ChoiceDecider("routine_0", confidence=None),
        ChoiceDecider("routine_99"),
        ChoiceDecider("routine_0", error=RuntimeError("down")),
    ],
)
def test_planner_low_confidence_unknown_or_failure_returns_none(decider):
    assert route(decider, "do my weekly report") is None


def test_option_probabilities_are_a_confidence_signal():
    decider = ChoiceDecider(
        "routine_0",
        confidence=None,
        probabilities={"planner": 0.1, "routine_0": 0.9, "routine_1": 0.0},
    )
    assert route(decider, "do my weekly report") is not None
    low = ChoiceDecider(
        "routine_0",
        confidence=0.4,
        probabilities={"planner": 0.2, "routine_0": 0.9, "routine_1": 0.1},
    )
    assert route(low, "do my weekly report") is None


def test_timeout_falls_through_to_the_planner():
    decider = ChoiceDecider("routine_0", delay=0.2)
    assert route(decider, "do my weekly report", timeout_s=0.01) is None


def test_empty_catalog_or_ineligible_text_never_calls_the_decider():
    decider = ChoiceDecider("routine_0")
    assert asyncio.run(routine_router.route(decider, {}, "do my weekly report")) is None
    for text in ("", "   ", "line one\nline two", "x" * 513):
        assert route(decider, text) is None
    assert decider.calls == []


def test_config_validation_for_routine_router_timeout():
    cfg = load_config(overrides={"routine_router": False, "routine_router_timeout_s": 0.8})
    assert cfg.routine_router is False and cfg.routine_router_timeout_s == 0.8
    with pytest.raises(ConfigError, match="routine_router_timeout_s"):
        load_config(overrides={"routine_router_timeout_s": 0})
    with pytest.raises(ConfigError, match="routine_router_timeout_s"):
        load_config(overrides={"routine_router_timeout_s": 11})


def test_session_replays_a_semantically_matched_routine_without_a_planner(tmp_path, monkeypatch):
    from test_routines import app

    async def run():
        async with app(tmp_path, monkeypatch) as client:
            await client.register()
            decider = ChoiceDecider("routine_0")
            monkeypatch.setattr("freefall.server.session.get_decider", lambda *_: decider)
            done = await client.ask("do the weekly report")
            assert done["state"] == "done"
            assert client.lines == ['type #1 "Jev"', "press #2"]
            assert [q.name for q in decider.calls[0][0]] == ["routine_match"]
            assert decider.calls[0][1] == "do the weekly report"

    asyncio.run(run())


def test_session_planner_choice_uses_the_planner(tmp_path, monkeypatch):
    from test_routines import app

    async def run():
        async with app(tmp_path, monkeypatch) as client:
            await client.register()
            from freefall.providers.fake import FakeProvider

            planner = FakeProvider(script=['done "fresh work"'])
            monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)
            decider = ChoiceDecider("planner")
            monkeypatch.setattr("freefall.server.session.get_decider", lambda *_: decider)
            done = await client.ask("a brand new task")
            assert done["state"] == "done"
            assert len(planner.calls) == 1
            assert [q.name for q in decider.calls[0][0]] == ["routine_match"]

    asyncio.run(run())


def test_session_with_router_disabled_does_not_call_the_decider(tmp_path, monkeypatch):
    from test_routines import app

    async def run():
        async with app(tmp_path, monkeypatch) as client:
            await client.register()
            client.session.cfg.routine_router = False
            from freefall.providers.fake import FakeProvider

            planner = FakeProvider(script=['done "fresh work"'])
            monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)
            decider = ChoiceDecider("routine_0")
            monkeypatch.setattr("freefall.server.session.get_decider", lambda *_: decider)
            done = await client.ask("do the weekly report")
            assert done["state"] == "done" and len(planner.calls) == 1
            assert all(q.name != "routine_match" for c in decider.calls for q in c[0])

    asyncio.run(run())
