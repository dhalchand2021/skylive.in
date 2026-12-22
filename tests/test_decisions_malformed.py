"""Offline tests for malformed OpenAI Decisions replies (#1062)."""

import asyncio

import httpx
import pytest

from freefall.commands import Command
from freefall.decide.base import MalformedDecision, Question
from freefall.decide.openai_decisions import OpenAIDecisions
from freefall.providers import _http
from freefall.safety.gate import SafetyGate


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text="not json"),
        httpx.Response(200, json={"nope": []}),
        httpx.Response(200, json=["not", "a", "dict"]),
        httpx.Response(200, json={"answers": "not a list"}),
    ],
)
def test_a_bad_decisions_reply_is_malformed_not_a_failed_backend(response, monkeypatch):
    transport = httpx.MockTransport(lambda _: response)
    mock_client = httpx.AsyncClient(transport=transport)
    monkeypatch.setattr("freefall.decide.openai_decisions.client", lambda _: mock_client)
    decider = OpenAIDecisions(api_key="fixture", base_url="https://mock.local/v1")
    q = Question(name="risk", kind="choice", instructions="risky?", options=("allow", "ask", "deny"))
    with pytest.raises(MalformedDecision):
        asyncio.run(decider.decide([q], text="click"))


def test_the_gate_asks_when_decisions_answers_garbage(monkeypatch):
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"nope": []}))
    mock_client = httpx.AsyncClient(transport=transport)
    monkeypatch.setattr("freefall.decide.openai_decisions.client", lambda _: mock_client)
    decider = OpenAIDecisions(api_key="fixture", base_url="https://mock.local/v1")
    gate = SafetyGate(decider=decider)
    verdict = asyncio.run(gate.check(Command("click", (10, 10), "click 10 10")))
    assert verdict.action == "confirm"
