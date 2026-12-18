"""Composite decider: confidence-gated cascade.

The fast primary answers confident questions directly; only uncertain
questions and failed/malformed primary replies go to the fallback. Failure
after an uncertain or malformed primary stays fail-closed.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest
from brain_host import as_brain_host

from freefall.commands import parse_line
from freefall.config import Config, ConfigError
from freefall.decide import get_decider
from freefall.decide.base import Answer, MalformedDecision, Question, risk
from freefall.decide.composite import CompositeDecider
from freefall.safety.egress import check as egress_check
from freefall.safety.egress import is_local
from freefall.safety.gate import SafetyGate
from freefall.cli import _key_vendor, _key_vendors, _vendor_has_key


@pytest.fixture(autouse=True)
def _mac_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


class Scripted:
    def __init__(self, name, handler):
        self.name = name
        self.handler = handler
        self.calls: list[list[Question]] = []
        self.kwargs: list[dict] = []

    async def decide(self, questions, *, text="", images=(), state=None):
        self.calls.append(list(questions))
        self.kwargs.append({"text": text, "images": images, "state": state})
        result = self.handler(questions)
        if isinstance(result, BaseException):
            raise result
        return result


def answers_for(questions, **by_kind):
    out = []
    for q in questions:
        value = by_kind.get(q.name, by_kind.get(q.kind))
        if callable(value):
            value = value(q)
        if isinstance(value, Answer):
            out.append(value)
        elif q.kind == "predicate":
            out.append(Answer(q.name, q.kind, probability=value, backend="test"))
        elif q.kind == "choice":
            out.append(Answer(q.name, q.kind, choice=value, backend="test"))
        else:
            out.append(Answer(q.name, q.kind, score=value, backend="test"))
    return out


def shaped(qs, backend, *, p=0.95, choice="a", choice_probs=None, score_conf=0.9):
    out = []
    for q in qs:
        if q.kind == "predicate":
            out.append(Answer(q.name, q.kind, probability=p, backend=backend))
        elif q.kind == "choice":
            out.append(Answer(q.name, q.kind, choice=choice, probabilities=choice_probs, backend=backend))
        else:
            out.append(Answer(q.name, q.kind, score=0.0, confidence=score_conf, backend=backend))
    return out


def questions():
    return [
        Question("done", "predicate", "done?"),
        Question("target", "choice", "which?", ["a", "b"]),
        risk(3),
    ]


def test_confident_primary_is_used_without_calling_the_fallback():
    primary = Scripted(
        "first",
        lambda qs: [
            Answer("done", "predicate", probability=0.95, backend="first"),
            Answer("target", "choice", choice="a", probabilities={"a": 0.9, "b": 0.1}, backend="first"),
            Answer("risk", "score", score=0.2, confidence=0.9, backend="first"),
        ],
    )
    fallback = Scripted("second", lambda qs: pytest.fail("fallback must not be called"))
    result = asyncio.run(
        CompositeDecider([primary, fallback]).decide(questions(), text="hi", images=(), state={"x": 1})
    )
    assert [a.backend for a in result] == ["first", "first", "first"]
    assert len(primary.calls) == 1 and fallback.calls == []
    assert primary.kwargs[0] == {"text": "hi", "images": (), "state": {"x": 1}}


def test_only_uncertain_questions_go_to_the_fallback_and_order_is_kept():
    primary = Scripted(
        "first",
        lambda qs: [
            Answer("done", "predicate", probability=0.95, backend="first"),
            Answer("target", "choice", choice="a", probabilities={"a": 0.55, "b": 0.45}, backend="first"),
            Answer("risk", "score", score=0.0, confidence=0.95, backend="first"),
        ],
    )
    fallback = Scripted(
        "second",
        lambda qs: [
            Answer(q.name, q.kind, choice="b", probabilities={"a": 0.2, "b": 0.8}, backend="second") for q in qs
        ],
    )
    result = asyncio.run(CompositeDecider([primary, fallback]).decide(questions()))
    assert [a.name for a in result] == ["done", "target", "risk"]
    assert [a.backend for a in result] == ["first", "second", "first"]
    assert result[1].choice == "b"
    assert [q.name for q in fallback.calls[0]] == ["target"]


def test_predicate_and_score_without_confidence_signals_are_trusted():
    # Predicate probability is its own signal; a choice/score without confidence
    # or probabilities has no signal and is trusted rather than always falling back.
    primary = Scripted(
        "first",
        lambda qs: [
            Answer("done", "predicate", probability=0.2, backend="first"),
            Answer("target", "choice", choice="b", backend="first"),
            Answer("risk", "score", score=1.0, backend="first"),
        ],
    )
    fallback = Scripted("second", lambda qs: pytest.fail("fallback must not be called"))
    result = asyncio.run(CompositeDecider([primary, fallback]).decide(questions()))
    assert [a.backend for a in result] == ["first", "first", "first"]


def test_network_failure_falls_back():
    primary = Scripted("first", lambda qs: httpx.ConnectError("down"))
    fallback = Scripted(
        "second",
        lambda qs: [Answer(q.name, q.kind, probability=0.9, choice="a", score=0.0, backend="second") for q in qs],
    )
    result = asyncio.run(CompositeDecider([primary, fallback]).decide(questions()))
    assert [a.backend for a in result] == ["second", "second", "second"]
    assert len(fallback.calls) == 1


def test_malformed_primary_falls_back():
    primary = Scripted("first", lambda qs: [Answer(qs[0].name, "predicate", probability=None)])
    fallback = Scripted(
        "second",
        lambda qs: [Answer(q.name, q.kind, probability=0.9, choice="a", score=0.0, backend="second") for q in qs],
    )
    result = asyncio.run(CompositeDecider([primary, fallback]).decide(questions()))
    assert {a.backend for a in result} == {"second"}
    assert len(fallback.calls) == 1


@pytest.mark.parametrize(
    "primary_result",
    [
        MalformedDecision("bad reply"),
        # valid but uncertain primary
        "uncertain",
    ],
)
def test_fallback_failure_after_uncertain_or_malformed_primary_fails_closed(primary_result):
    if primary_result == "uncertain":
        primary = Scripted(
            "first", lambda qs: [Answer(q.name, q.kind, probability=0.5, choice="a", score=0.0) for q in qs]
        )
    else:
        primary = Scripted("first", lambda qs: primary_result)
    fallback = Scripted("second", lambda qs: httpx.ConnectError("down"))
    with pytest.raises(MalformedDecision):
        asyncio.run(CompositeDecider([primary, fallback]).decide(questions()))


def test_malformed_fallback_fails_closed():
    primary = Scripted("first", lambda qs: httpx.ConnectError("down"))
    fallback = Scripted("second", lambda qs: MalformedDecision("bad reply"))
    with pytest.raises(MalformedDecision):
        asyncio.run(CompositeDecider([primary, fallback]).decide(questions()))


def test_all_network_failures_propagate_the_error():
    primary = Scripted("first", lambda qs: httpx.ConnectError("first down"))
    fallback = Scripted("second", lambda qs: httpx.ConnectTimeout("second down"))
    with pytest.raises(httpx.ConnectTimeout):
        asyncio.run(CompositeDecider([primary, fallback]).decide(questions()))


def test_fallback_is_final_even_if_its_answers_are_not_confident():
    primary = Scripted(
        "first",
        lambda qs: [
            Answer(q.name, q.kind, probability=0.5, choice="a", score=0.0, confidence=0.5, backend="first") for q in qs
        ],
    )
    fallback = Scripted(
        "second",
        lambda qs: [
            Answer(q.name, q.kind, probability=0.55, choice="b", score=1.0, confidence=0.55, backend="second")
            for q in qs
        ],
    )
    result = asyncio.run(CompositeDecider([primary, fallback]).decide(questions()))
    assert {a.backend for a in result} == {"second"}
    assert result[1].choice == "b"


def test_three_backends_cascade_only_uncertain_questions():
    first = Scripted(
        "first",
        lambda qs: shaped(qs, "first", p=0.95, choice="a", choice_probs={"a": 0.5, "b": 0.5}, score_conf=0.9),
    )
    second = Scripted(
        "second",
        lambda qs: shaped(qs, "second", p=0.95, choice="a", choice_probs={"a": 0.5, "b": 0.5}, score_conf=0.9),
    )
    third = Scripted(
        "third",
        lambda qs: shaped(qs, "third", p=0.95, choice="b", choice_probs={"a": 0.2, "b": 0.8}, score_conf=0.9),
    )
    result = asyncio.run(CompositeDecider([first, second, third]).decide(questions()))
    assert [a.name for a in result] == ["done", "target", "risk"]
    assert [a.backend for a in result] == ["first", "third", "first"]
    assert [q.name for q in second.calls[0]] == ["target"]
    assert [q.name for q in third.calls[0]] == ["target"]


def test_gate_uses_fallback_for_an_uncertain_risk_and_asks_when_all_fail():
    unsafe = parse_line("click 500 300")
    task = "Task: open the weather app"

    def run(primary, fallback):
        gate = SafetyGate(CompositeDecider([primary, fallback]), platform="macos")
        return asyncio.run(gate.check(unsafe, None, task))

    fallback = Scripted(
        "openai",
        lambda qs: [Answer(q.name, q.kind, score=4, backend="openai") for q in qs],
    )
    primary = Scripted(
        "jev",
        lambda qs: [Answer(q.name, q.kind, score=0, confidence=0.4, backend="jev") for q in qs],
    )
    verdict = run(primary, fallback)
    assert verdict.action == "confirm" and verdict.backend == "composite:jev|openai"
    assert [q.name for q in fallback.calls[0]] == ["risk"]

    uncertain = Scripted(
        "jev",
        lambda qs: [Answer(q.name, q.kind, score=0, confidence=0.4, backend="jev") for q in qs],
    )
    failing = Scripted("openai", lambda qs: httpx.ConnectError("down"))
    verdict = run(uncertain, failing)
    assert verdict.action == "confirm" and verdict.risk is None
    assert verdict.backend.startswith("composite:jev|openai (malformed reply)")


def test_get_decider_parses_composite_and_reports_bad_specs():
    d = get_decider("composite:local|local", Config())
    assert isinstance(d, CompositeDecider)
    assert d.name == "composite:local|local"
    assert len(d.deciders) == 2
    assert isinstance(get_decider("cascade:local|local", Config()), CompositeDecider)
    with pytest.raises(ConfigError, match="composite decider needs"):
        get_decider("composite:local", Config())
    with pytest.raises(ConfigError, match="composite decider needs"):
        get_decider("composite:", Config())


def test_egress_allowlist_handles_composites():
    local = Config(provider="fake:demo", decider="local", live_provider="gemini-live:gemini-4-live")
    assert is_local("decider", "composite:local|local", local)
    assert egress_check("decider", "composite:local|nemotron", local) == "composite:local|nemotron"
    cloud = "composite:jev:openrouter:typesafe/jev-1.14|openai:gpt-6-luna"
    assert not is_local("decider", cloud, local)
    with pytest.raises(ValueError, match="not allowed"):
        egress_check("decider", cloud, local)
    configured = Config(provider="fake:demo", decider=cloud, live_provider="gemini-live:gemini-4-live")
    assert egress_check("decider", cloud, configured) == cloud
    with pytest.raises(ValueError, match="not allowed"):
        egress_check("decider", "composite:jev:openrouter:typesafe/jev-1.14|local", configured)
    widened = Config(
        provider="fake:demo",
        decider="local",
        allowed_deciders=["jev:openrouter:typesafe/jev-1.14", "openai"],
        live_provider="gemini-live:gemini-4-live",
    )
    assert egress_check("decider", cloud, widened) == cloud


def test_composite_keys_need_every_backend(monkeypatch):
    spec = "composite:jev:openrouter:typesafe/jev-1.14|openai:gpt-6-luna"
    assert _key_vendors(spec) == ["openrouter", "openai"]
    assert _key_vendor(spec) == "openrouter"
    assert _key_vendor("composite:local|local") is None
    for env in ("OPENROUTER_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(env, raising=False)
    cfg = Config()
    assert not _vendor_has_key(cfg, spec)
    monkeypatch.setenv("OPENROUTER_API_KEY", "x")
    assert not _vendor_has_key(cfg, spec)
    monkeypatch.setenv("OPENAI_API_KEY", "y")
    assert _vendor_has_key(cfg, spec)
    assert _vendor_has_key(cfg, "composite:local|local")
