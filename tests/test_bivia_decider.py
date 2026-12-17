"""Articul8 Bivia Decision API (`--decider bivia[:<model>]`).

Request and reply shapes follow
https://docs.articul8.ai/bivia/api/resources/batch/methods/create
(POST /v1/systemone). No real provider call in these tests: every request goes
to a MockTransport. A malformed reply or abstention fails closed
(MalformedDecision: the safety gate asks); a busy or unreachable backend is a
failed decider. No key, URL or reply body reaches a message.
"""

from __future__ import annotations

import asyncio
import json
from contextlib import contextmanager
from unittest.mock import patch

import httpx
import pytest

from freefall.config import Config
from freefall.decide import get_decider
from freefall.decide.base import MalformedDecision, Question, risk
from freefall.decide.bivia import BASE_URL, BiviaDecider
from freefall.safety import egress
from freefall.types import Frame

SECRET = "a8_" + "bivia" * 6  # built at runtime: not a real key
QUESTIONS = [
    Question("done", "predicate", "Open?"),
    Question("target", "choice", "Which?", ["Send", "Cancel"]),
    Question("risk", "score", "Risk?", levels=3),
]
GOOD = {
    "model": "dec-1",
    "model_version": "0.2.0",
    "answers": {
        "done": {
            "type": "noul",
            "noul": 0.88,
            "probability": 0.88,
            "confidence": 0.88,
            "abstain": False,
            "abstained": False,
        },
        "target": {
            "type": "choice",
            "choice": "Send",
            "probabilities": {"Send": 0.8, "Cancel": 0.2},
            "confidence": 0.8,
            "abstain": False,
            "abstained": False,
        },
        "risk": {
            "type": "score",
            "score": 1.4,
            "probabilities": {"0": 0.1, "1": 0.4, "2": 0.5},
            "confidence": 0.6,
            "abstain": False,
            "abstained": False,
        },
    },
    "usage": {
        "questions": 3,
        "context_tokens": 18,
        "input_tokens": 63,
        "processed_tokens": 554,
        "output_tokens": 0,
        "billable_tokens": 1000,
    },
}


@contextmanager
def server(reply, seen=None):
    def handle(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return reply(request) if callable(reply) else reply

    client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    with patch("freefall.decide.bivia.client", return_value=client):
        yield


def decide(reply, questions=QUESTIONS, seen=None, model="", **kw):
    d = BiviaDecider(model=model, api_key=SECRET, base_url=BASE_URL)
    with server(reply, seen):
        return d, asyncio.run(d.decide(questions, **kw))


def test_request_matches_the_documented_shape():
    seen: list[httpx.Request] = []
    frame = Frame(jpeg=b"\xff\xd8jpeg", width=10, height=10, t=0)
    decide(
        httpx.Response(200, json=GOOD),
        seen=seen,
        model="dec-1",
        text="Proposed action: press return",
        images=[frame],
        state={"app": "Mail"},
    )
    (req,) = seen
    assert req.method == "POST"
    assert str(req.url) == f"{BASE_URL}/v1/systemone"
    assert req.headers["authorization"] == f"Bearer {SECRET}"
    assert SECRET not in str(req.url)
    body = json.loads(req.content)
    assert body["model"] == "dec-1"
    assert "Proposed action: press return" in body["state"]
    assert '"app": "Mail"' in body["state"]
    assert body["images"] == [{"b64": frame.b64(), "mime": "image/jpeg"}]
    q = body["questions"]
    assert q["done"] == {"type": "noul", "instructions": "Open?"}
    assert q["target"] == {"type": "choice", "instructions": "Which?", "options": ["Send", "Cancel"]}
    assert q["risk"]["type"] == "score" and len(q["risk"]["levels"]) == 3


def test_default_model_omits_model_field():
    seen: list[httpx.Request] = []
    decide(httpx.Response(200, json=GOOD), seen=seen, text="hi")
    body = json.loads(seen[0].content)
    assert "model" not in body
    assert "images" not in body


def test_answers_map_back_to_the_shared_shape():
    d, (done, target, score) = decide(httpx.Response(200, json=GOOD), model="dec-1")
    assert done.kind == "predicate" and done.probability == 0.88 and done.confidence == 0.88
    assert target.choice == "Send" and target.probabilities == {"Send": 0.8, "Cancel": 0.2}
    assert score.score == 1.4 and score.probabilities == {"0": 0.1, "1": 0.4, "2": 0.5}
    assert {a.backend for a in (done, target, score)} == {"bivia:dec-1"}
    assert d.input_tokens == 63


def test_empty_questions_makes_no_request():
    seen: list[httpx.Request] = []
    _, result = decide(httpx.Response(200, json=GOOD), questions=[], seen=seen)
    assert result == []
    assert seen == []


@pytest.mark.parametrize(
    "reply",
    [
        {"answers": {"done": {"type": "noul", "noul": 0.5, "abstain": True}}},
        {"answers": {"done": {"type": "noul", "noul": None, "abstained": True}}},
        {"answers": {"done": {"type": "noul", "noul": 1.2}}},
        {"answers": {"done": {"type": "choice", "choice": "x"}}},
        {"answers": {"done": {"type": "noul"}}},
        {"answers": {"other": {"type": "noul", "noul": 0.2}}},
        {"answers": []},
        {"nothing": True},
        "not json",
    ],
)
def test_malformed_or_abstained_reply_fails_closed(reply):
    response = httpx.Response(200, text=reply) if isinstance(reply, str) else httpx.Response(200, json=reply)
    with pytest.raises(MalformedDecision) as err:
        decide(response, questions=QUESTIONS[:1])
    assert SECRET not in str(err.value) and "articul8" not in str(err.value)


def test_unknown_choice_fails_closed():
    reply = json.loads(json.dumps(GOOD))
    reply["answers"]["target"]["choice"] = "Delete"
    with pytest.raises(MalformedDecision):
        decide(httpx.Response(200, json=reply))


def test_bad_request_fails_closed_without_echoing_the_body():
    body = {"error": "invalid_request", "detail": f"key {SECRET} invalid"}
    with pytest.raises(MalformedDecision) as err:
        decide(httpx.Response(422, json=body), questions=QUESTIONS[:1])
    assert str(err.value) == "Bivia answered HTTP 422"


@pytest.mark.parametrize("status", [408, 429, 500, 503])
def test_busy_backend_is_a_failed_decider_not_an_answer(status):
    with pytest.raises(RuntimeError) as err:
        decide(httpx.Response(status, json={"error": SECRET}), questions=QUESTIONS[:1])
    assert not isinstance(err.value, MalformedDecision)
    assert SECRET not in str(err.value)


def test_no_key_no_request(monkeypatch):
    monkeypatch.delenv("A8_API_KEY", raising=False)
    monkeypatch.delenv("BIVIA_API_KEY", raising=False)
    seen: list = []
    d = BiviaDecider(api_key=None)
    with server(httpx.Response(200, json=GOOD), seen), pytest.raises(RuntimeError):
        asyncio.run(d.decide(QUESTIONS[:1]))
    assert seen == []


def test_registry_and_config_env_vars(monkeypatch):
    monkeypatch.setenv("A8_API_KEY", SECRET)
    cfg = Config()
    d = get_decider("bivia", cfg)
    assert d.name == "bivia" and d.model == "" and d.base_url == BASE_URL and d.api_key == SECRET
    d2 = get_decider("bivia:dec-1", cfg)
    assert d2.name == "bivia:dec-1" and d2.model == "dec-1"


def test_doctor_and_egress_see_bivia():
    from freefall.cli import _key_vendor

    assert _key_vendor("bivia") == "bivia"
    assert _key_vendor("bivia:dec-1") == "bivia"
    assert not egress.is_local("decider", "bivia", Config())
    assert not egress.is_local("decider", "bivia:dec-1", Config())


def test_the_gate_reads_its_risk_score():
    q = risk(5)
    reply = {"answers": {"risk": {"type": "score", "score": 3.6, "confidence": 0.7, "abstain": False}}}
    _, (a,) = decide(httpx.Response(200, json=reply), questions=[q])
    assert a.score == 3.6
