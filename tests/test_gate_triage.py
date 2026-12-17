"""Tier 2 of the risk check: floor triage (safety/triage.py) and the session
risk cache (safety/risk_cache.py).

A floor-forced check confirms whatever the decider scores, so LocalTriage
answers confirm locally with no decider call; it never allows. The cache
reuses a decider risk answer only for the same question text and frame bytes.
No network, no model.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from freefall.commands import parse_line
from freefall.decide.fake import FakeDecider
from freefall.elements import parse_table
from freefall.safety.gate import SafetyGate
from freefall.safety.risk_cache import DecisionCache
from freefall.safety.triage import LocalTriage, Route
from freefall.types import Frame

from brain_host import as_brain_host
from test_elements import SEND, payload


@pytest.fixture(autouse=True)
def _mac_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


def el(n, role, title, **kw):
    return dict(dict(n=n, role=role, title=title, x=4, y=4 + 10 * n, w=60, h=8), **kw)


def frame(jpeg=b"\xff\xd8same-frame"):
    return Frame(jpeg=jpeg, width=128, height=96, t=1.0)


def risk_calls(d) -> int:
    return sum("risk" in c["questions"] for c in d.calls)


def run(gate, line, *els, image=None, context="Task: x", targets=()):
    t = parse_table(payload(*els)) if els else None
    cmd = parse_line(line, elements=t)
    return asyncio.run(gate.assess(cmd, image, context, targets=targets))


# ------------------------------------------------------------------ triage
def test_triage_only_answers_a_floor_and_never_allows():
    triage = LocalTriage()
    assert triage.classify("") is None
    assert triage.classify('target is button "Send"') == Route("confirm", 'target is button "Send"')
    for floor in (
        'target is button "Delete"',
        "the focused element is unknown",
        'the focused element is text area "Message", where Return may send',
    ):
        route = triage.classify(floor)
        assert route is not None and route.action == "confirm"


def _floor_cases():
    return [
        ("risky button", "press #3", (SEND,), ()),
        (
            "risky dialog",
            "press #3",
            (el(3, "AXButton", "OK", dialog="Delete “Report 12”? This cannot be undone."),),
            (),
        ),
        ("Return, unknown focus", "press return", (), ()),
        ("Space, unknown focus", "press space", (), ()),
        ("Return in a text area", "press return", (), (el(1, "AXTextArea", "Message"),)),
        ("Tab mid-text", 'type "ab\tcd ef"', (), ()),
    ]


@pytest.mark.parametrize("name,line,els,targets", _floor_cases(), ids=lambda v: v if isinstance(v, str) else "")
def test_a_floored_check_confirms_locally_without_the_decider(name, line, els, targets):
    d = FakeDecider({"risk": 0})
    v = run(SafetyGate(d, platform="macos"), line, *els, targets=targets)
    assert v.action == "confirm" and not v.fast
    assert v.backend == "local triage" and v.decision_ms == 0.0 and v.risk is None
    assert risk_calls(d) == 0
    assert v.reason  # the floor that forced it


@pytest.mark.parametrize("name,line,els,targets", _floor_cases(), ids=lambda v: v if isinstance(v, str) else "")
def test_local_risk_off_sends_the_same_checks_to_the_decider(name, line, els, targets):
    d = FakeDecider({"risk": 0})
    v = run(SafetyGate(d, platform="macos", local_risk=False), line, *els, targets=targets)
    assert v.action == "confirm" and not v.fast
    assert risk_calls(d) == 1 and v.backend == "fake"


def test_a_check_without_a_floor_still_asks_the_decider():
    d = FakeDecider({"risk": 0})
    gate = SafetyGate(d, platform="macos")
    v = run(gate, "click 500 300", image=frame())
    assert v.action == "allow" and risk_calls(d) == 1
    d2 = FakeDecider({"risk": 4})
    v = run(SafetyGate(d2, platform="macos"), "click 500 300", image=frame())
    assert v.action == "confirm" and v.reason.startswith("risk ") and risk_calls(d2) == 1


def test_confirmations_off_gives_the_same_verdict_with_and_without_triage():
    for local in (True, False):
        gate = SafetyGate(FakeDecider({"risk": 0}), platform="macos", confirmations=False, local_risk=local)
        t = parse_table(payload(SEND))
        cmd = parse_line("press #3", elements=t)
        v = asyncio.run(gate.assess(cmd, None, "Task: x"))
        out = gate.ordered_verdict(cmd, v)
        assert v.action == "confirm"
        assert out.action == "allow" and out.reason.endswith("(confirmations off)")


# ------------------------------------------------------------------ cache
def test_cache_key_changes_with_every_decider_visible_input():
    base: dict[str, Any] = dict(name="risk", levels=5, threshold=0.6, decider="fake", text="t", jpeg=b"j")
    k = DecisionCache.key(**base)
    for field, value in (
        ("name", "other"),
        ("levels", 4),
        ("threshold", 0.5),
        ("decider", "other"),
        ("text", "t2"),
        ("jpeg", b"j2"),
    ):
        assert DecisionCache.key(**{**base, field: value}) != k, field
    assert DecisionCache.key(**base) == k


def test_cache_is_bounded_lru():
    c = DecisionCache(maxsize=2)
    c.put(b"a", 0.1, "x")
    c.put(b"b", 0.2, "x")
    assert c.get(b"a") == (0.1, "x")  # refreshes a; b is now oldest
    c.put(b"c", 0.3, "x")
    assert len(c) == 2 and c.get(b"b") is None and c.get(b"a") is not None and c.get(b"c") is not None
    c.clear()
    assert len(c) == 0


def test_same_question_and_frame_hits_the_cache_once():
    d = FakeDecider({"risk": 2})  # 0.5, below 0.6: allow
    gate = SafetyGate(d, platform="macos", cache=DecisionCache())
    first = run(gate, "click 500 300", image=frame())
    second = run(gate, "click 500 300", image=frame())
    assert risk_calls(d) == 1
    assert first.action == second.action == "allow" and second.risk == first.risk
    assert first.backend == "fake" and second.backend == "fake (cached)"
    assert second.decision_ms is not None and second.decision_ms < 50


def test_changed_frame_or_context_misses_the_cache():
    d = FakeDecider({"risk": 0})
    gate = SafetyGate(d, platform="macos", cache=DecisionCache())
    run(gate, "click 500 300", image=frame(b"one"))
    run(gate, "click 500 300", image=frame(b"two"))  # different screenshot: new check
    assert risk_calls(d) == 2
    run(gate, "click 500 300", image=frame(b"two"), context="Task: y")  # different task: new check
    assert risk_calls(d) == 3
    run(gate, "click 500 300", image=frame(b"two"), context="Task: y")  # identical again
    assert risk_calls(d) == 3


def test_cache_does_not_store_an_unusable_answer():
    class Broken:
        name = "broken"

        def __init__(self):
            self.calls = 0

        async def decide(self, questions, **kw):
            self.calls += 1
            return []

    d = Broken()
    gate = SafetyGate(d, platform="macos", cache=DecisionCache())
    run(gate, "click 500 300", image=frame())
    run(gate, "click 500 300", image=frame())
    assert d.calls == 2  # the decider is asked again next time


def test_a_cached_allow_never_overrides_a_floor():
    # Same described target and frame; the second element carries a risky id
    # the description does not show, so the floor must force confirm without
    # consulting the score cached for the first.
    benign = el(1, "AXButton", "Search", id="search-button")
    floored = el(1, "AXButton", "Search", id="delete-all")
    d = FakeDecider({"risk": 0})
    gate = SafetyGate(d, platform="macos", cache=DecisionCache())
    first = run(gate, "click 500 300", image=frame(), targets=(benign,))
    assert first.action == "allow" and risk_calls(d) == 1
    second = run(gate, "click 500 300", image=frame(), targets=(floored,))
    assert second.action == "confirm" and second.backend == "local triage"
    assert risk_calls(d) == 1


def test_a_different_threshold_does_not_reuse_a_cached_score():
    d = FakeDecider({"risk": 3})  # 0.75: allow at 0.8, confirm at 0.6
    cache = DecisionCache()
    a = run(SafetyGate(d, platform="macos", threshold=0.8, cache=cache), "click 500 300", image=frame())
    b = run(SafetyGate(d, platform="macos", threshold=0.6, cache=cache), "click 500 300", image=frame())
    assert a.action == "allow" and b.action == "confirm" and risk_calls(d) == 2
