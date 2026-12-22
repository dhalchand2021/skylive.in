"""A failed decision call is logged through the scrubber, like its siblings.

Every other error log in brain/loop.py goes through `error_text` (lines 1961,
2449, 2466, 2477, 2480), which cuts each URL to its scheme and host "so a path
or query that carries a key never shows". The decision_error log used
`str(exc)`, and an HTTP error from a decision backend carries the request URL,
built from a base_url that cli.py:936 deliberately keeps out of the same log.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest
from brain_host import as_brain_host

from freefall.act.executor import Executor
from freefall.act.quartz import DryRunBackend
from freefall.brain import Brain, BrainConfig
from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.decide.base import Question
from freefall.safety.gate import SafetyGate
from freefall.safety.killswitch import KillSwitch
from freefall.types import DisplayGeometry, Frame

KEY = "sk-live-abcd1234efgh5678ijkl"
URL = f"https://gw.example/v1/{KEY}/decisions"
DISPLAY = DisplayGeometry(1, 0, 0, 1512, 982, 2.0)


class Failing:
    """A decision backend whose call fails the way httpx fails."""

    name = "failing"

    def __init__(self, exc: Exception) -> None:
        self.exc = exc

    async def decide(self, questions, *, text="", images=()):
        raise self.exc

    def close(self):
        pass


def http_status_error() -> Exception:
    resp = httpx.Response(401, request=httpx.Request("POST", URL))
    try:
        resp.raise_for_status()
    except httpx.HTTPStatusError as exc:
        return exc
    raise AssertionError("raise_for_status did not raise")


CASES = {
    "http status": http_status_error,
    "connect": lambda: httpx.ConnectError(f"connection refused to {URL}"),
    "plain": lambda: RuntimeError(f"backend said no for {URL}"),
}


def brain_with(monkeypatch, decider, printed: list[str]):
    as_brain_host(monkeypatch, "macos")
    clock = SessionClock()
    ring = FrameRing()
    ring.push(Frame(b"\xff\xd8jpeg", 1280, 831, clock.now(), display=DISPLAY))
    ks = KillSwitch()
    return Brain(
        provider=None,
        decider=decider,
        ring=ring,
        executor=Executor(DryRunBackend(), clock, ks),
        gate=SafetyGate(decider, platform="macos"),
        clock=clock,
        killswitch=ks,
        config=BrainConfig(max_turns=1),
        printer=printed.append,
    )


@pytest.mark.parametrize("case", sorted(CASES))
def test_no_key_reaches_the_log_or_the_terminal(monkeypatch, case: str) -> None:
    printed: list[str] = []
    brain = brain_with(monkeypatch, Failing(CASES[case]()), printed)
    logged: list[dict] = []
    brain._log = lambda type_, **fields: logged.append({"type": type_, **fields})

    answers = asyncio.run(brain._decide([Question(name="risk", kind="score", instructions="how risky")], text="hi"))

    assert answers is None, "a failed decision must answer nothing"
    (event,) = [e for e in logged if e["type"] == "decision_error"]
    assert KEY not in event["error"], f"the key is in the log: {event['error']}"
    assert KEY not in "\n".join(printed), "the key is on the terminal"
    # Still says what went wrong, and still names the host.
    assert "gw.example" in event["error"] or type(CASES[case]()).__name__ in event["error"]


def test_the_question_names_are_still_logged(monkeypatch) -> None:
    # The control: the event keeps the field the operator reads it for.
    printed: list[str] = []
    brain = brain_with(monkeypatch, Failing(RuntimeError("plain failure")), printed)
    logged: list[dict] = []
    brain._log = lambda type_, **fields: logged.append({"type": type_, **fields})
    asyncio.run(brain._decide([Question(name="risk", kind="score", instructions="how risky")], text="hi"))
    (event,) = [e for e in logged if e["type"] == "decision_error"]
    assert event["questions"] == ["risk"]
    assert "plain failure" in event["error"]
