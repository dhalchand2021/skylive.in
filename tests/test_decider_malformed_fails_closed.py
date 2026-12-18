"""Every decider fails closed on a reply it cannot read.

decide/base.py says a backend that answers with nothing usable raises
MalformedDecision, "so the safety gate asks instead of falling back to the
offline check", and the gate repeats it at the call site: "The offline check
is for a decider that failed or timed out, not one that answered nonsense."

nemotron and gemini-decision kept that promise; structured, jev and the
OpenAI Decisions adapter let a bare ValueError or KeyError out, which lands
on the gate's "decider failed" branch and allows the action.
"""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from unittest.mock import patch

import httpx
import pytest

from freefall.commands import parse_line
from freefall.decide.base import MalformedDecision, Question
from freefall.decide.jev import JevDecider
from freefall.decide.openai_decisions import OpenAIDecisions
from freefall.decide.structured import StructuredDecider
from freefall.providers.base import Message, Provider
from freefall.safety.gate import SafetyGate
from brain_host import as_brain_host

QUESTIONS = [Question("risk", "score", "Risk?", levels=5)]


@pytest.fixture(autouse=True)
def _mac_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


@contextmanager
def server(reply):
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: reply))
    with (
        patch("httpx.AsyncClient", return_value=client),
        patch("freefall.decide.openai_decisions.client", return_value=client),
    ):
        yield


class Truncated(Provider):
    """A provider whose reply is cut off mid-object, as a dropped chunk leaves it."""

    name = "fake:truncated"

    async def stream(self, messages: list[Message], images=(), tools=(), max_tokens=600):
        yield '{"answers": [{"name": "risk", "type": "score", "sco'


def deciders():
    return [
        ("structured", StructuredDecider(Truncated()), None),
        ("jev", JevDecider(api_key="test"), httpx.Response(200, json={"answers": "not an object"})),
        ("openai_decisions", OpenAIDecisions(api_key="test"), httpx.Response(200, json={"no_answers": True})),
    ]


@pytest.mark.parametrize("name,decider,reply", deciders(), ids=[d[0] for d in deciders()])
def test_unreadable_reply_raises_malformed_decision(name, decider, reply):
    """A reply the backend cannot parse must raise MalformedDecision, not a
    bare ValueError or KeyError, so the gate can tell it apart from a backend
    that could not be reached."""
    with server(reply) if reply is not None else _nothing():
        with pytest.raises(MalformedDecision):
            asyncio.run(decider.decide(QUESTIONS, text="hi"))


@pytest.mark.parametrize("name,decider,reply", deciders(), ids=[d[0] for d in deciders()])
def test_gate_asks_instead_of_allowing(name, decider, reply):
    """The gate must ask. Falling through to the offline check scores a click
    with no risk word in the task at 0.0 and allows it, so a click that lands
    on Empty Trash would run with no confirmation."""
    gate = SafetyGate(decider, platform="macos")
    with server(reply) if reply is not None else _nothing():
        verdict = asyncio.run(gate.assess(parse_line("click 812 640"), context="tidy up my photo library"))
    assert verdict.action == "confirm", f"{name} allowed the click: {verdict!r}"
    assert verdict.risk is None


@contextmanager
def _nothing():
    yield
