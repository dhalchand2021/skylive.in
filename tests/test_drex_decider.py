"""Nace Drex on the Nace console (`--decider drex`).

Request and reply shapes follow https://console.nace.ai/docs (POST
/v1/systemone, the System One shape Jev uses). No real provider call in these
tests: every request goes to a MockTransport. A malformed reply fails closed
(MalformedDecision: the safety gate asks); a busy or unreachable backend is a
failed decider. No key, URL or reply body reaches a message.
"""

from __future__ import annotations

import asyncio
import base64
import json
import tomllib
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

from freefall.config import Config
from freefall.decide import get_decider
from freefall.decide.base import MalformedDecision, Question, risk
from freefall.decide.drex import CLIENT, MODEL, DrexDecider
from freefall.decide.jev import JevDecider
from freefall.safety import egress
from freefall.types import Frame

SECRET = "nace_sk_" + "drex" * 6  # built at runtime: not a real key
QUESTIONS = [
    Question("done", "predicate", "Open?"),
    Question("target", "choice", "Which?", ["Send", "Cancel"]),
    Question("risk", "score", "Risk?", levels=3),
]
GOOD = {
    "model": "drex-max-v2",
    "answers": {
        "done": {"type": "noul", "noul": 0.9},
        "target": {"type": "choice", "choice": "Send", "probabilities": {"Send": 0.8, "Cancel": 0.2}},
        "risk": {"type": "score", "score": 1.4},
    },
    "usage": {"input_tokens": 120, "output_tokens": 36},
}


@contextmanager
def server(reply, seen=None):
    def handle(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return reply(request) if callable(reply) else reply

    client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    with patch("freefall.decide.drex.client", return_value=client):
        yield


def decide(reply, questions=QUESTIONS, seen=None, **kw):
    d = DrexDecider(api_key=SECRET)
    with server(reply, seen):
        return d, asyncio.run(d.decide(questions, **kw))


def test_request_matches_the_documented_shape():
    seen: list[httpx.Request] = []
    frame = Frame(jpeg=b"\xff\xd8jpeg", width=10, height=10, t=0)
    decide(
        httpx.Response(200, json=GOOD),
        seen=seen,
        text="Proposed action: click 5 5",
        images=[frame],
        state={"app": "Mail"},
    )
    (req,) = seen
    assert req.method == "POST"
    assert str(req.url) == "https://console.nace.ai/v1/systemone"
    assert req.headers["authorization"] == f"Bearer {SECRET}"
    body = json.loads(req.content)
    assert body["model"] == MODEL == "drex-latest"
    (name,) = body["assets"]
    assert body["assets"][name] == {
        "type": "image",
        "format": "jpg",
        "data_base64": base64.b64encode(frame.jpeg).decode(),
    }
    assert body["state"] == {"text": "Proposed action: click 5 5", "context": {"app": "Mail"}, "frames": [name]}
    assert body["questions"]["done"] == {"instructions": "Open?", "type": "noul"}
    assert body["questions"]["target"]["criteria"] == {"Send": "Send", "Cancel": "Cancel"}
    assert len(body["questions"]["risk"]["criteria"]) == 3


def test_text_only_sends_no_assets():
    seen: list[httpx.Request] = []
    decide(httpx.Response(200, json=GOOD), seen=seen, text="hi")
    body = json.loads(seen[0].content)
    assert "assets" not in body and "frames" not in body["state"]


def test_every_request_names_freefall_and_its_version():
    # Nace counts traffic by X-Nace-Client; it must match the package's own name and version.
    project = tomllib.loads((Path(__file__).resolve().parents[1] / "pyproject.toml").read_text())["project"]
    seen: list[httpx.Request] = []
    decide(httpx.Response(200, json=GOOD), seen=seen)
    assert CLIENT == f"{project['name']}/{project['version']}"
    assert seen[0].headers["x-nace-client"] == CLIENT
    assert seen[0].headers["user-agent"] == CLIENT


def test_answers_map_back_to_the_shared_shape():
    _, (done, target, score) = decide(httpx.Response(200, json=GOOD))
    assert done.kind == "predicate" and done.probability == 0.9
    assert target.choice == "Send" and target.probabilities == {"Send": 0.8, "Cancel": 0.2}
    assert score.score == 1.4
    assert {a.backend for a in (done, target, score)} == {"drex:drex-latest"}


@pytest.mark.parametrize(
    "reply",
    [
        {"answers": {"done": {"type": "noul", "noul": 1.2}}},
        {"answers": {"done": {"type": "noul"}}},
        {"answers": {"other": {"type": "noul", "noul": 0.2}}},
        {"answers": []},
        {"nothing": True},
        "not json",
    ],
)
def test_malformed_reply_fails_closed(reply):
    response = httpx.Response(200, text=reply) if isinstance(reply, str) else httpx.Response(200, json=reply)
    with pytest.raises(MalformedDecision) as err:
        decide(response, questions=QUESTIONS[:1])
    assert SECRET not in str(err.value) and "nace.ai" not in str(err.value)


def test_unknown_choice_fails_closed():
    reply = json.loads(json.dumps(GOOD))
    reply["answers"]["target"]["choice"] = "Delete"
    with pytest.raises(MalformedDecision):
        decide(httpx.Response(200, json=reply))


def test_bad_request_fails_closed_without_echoing_the_body():
    with pytest.raises(MalformedDecision) as err:
        decide(httpx.Response(401, json={"error": {"message": f"key {SECRET} invalid"}}), questions=QUESTIONS[:1])
    assert str(err.value) == "Drex answered HTTP 401"


@pytest.mark.parametrize("status", [408, 429, 500, 503])
def test_busy_backend_is_a_failed_decider_not_an_answer(status):
    with pytest.raises(RuntimeError) as err:
        decide(httpx.Response(status, json={"error": {"message": SECRET}}), questions=QUESTIONS[:1])
    assert not isinstance(err.value, MalformedDecision)
    assert SECRET not in str(err.value)


def test_no_key_no_request(monkeypatch):
    monkeypatch.delenv("NACE_API_KEY", raising=False)
    monkeypatch.delenv("DREX_API_KEY", raising=False)
    seen: list = []
    with server(httpx.Response(200, json=GOOD), seen), pytest.raises(RuntimeError):
        asyncio.run(DrexDecider().decide(QUESTIONS[:1]))
    assert seen == []


def test_registry_keys_and_base_url(monkeypatch):
    monkeypatch.setenv("NACE_API_KEY", SECRET)
    d = get_decider("drex", Config())
    assert isinstance(d, DrexDecider) and d.model == "drex-latest" and d.api_key == SECRET
    assert get_decider("drex:drex-max-v2", Config()).model == "drex-max-v2"
    monkeypatch.delenv("NACE_API_KEY")
    monkeypatch.setenv("DREX_API_KEY", "other")
    assert get_decider("drex", Config()).api_key == "other"
    monkeypatch.setenv("FREEFALL_NACE_BASE_URL", "https://drex.example.com/v1/")
    assert get_decider("drex", Config()).base_url == "https://drex.example.com/v1"


def test_openrouter_route_uses_the_openrouter_key(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-key")
    d = get_decider("drex:openrouter:nace-ai/drex-max-v2", Config())
    assert isinstance(d, JevDecider) and d.openrouter
    assert d.model == "nace-ai/drex-max-v2" and d.api_key == "or-key"


def test_doctor_and_egress_see_the_right_key():
    from freefall.cli import _key_vendor

    assert _key_vendor("drex") == "nace"
    assert _key_vendor("drex:drex-max-v2") == "nace"
    assert _key_vendor("drex:openrouter:nace-ai/drex-max-v2") == "openrouter"
    assert not egress.is_local("decider", "drex", Config())


def test_the_gate_reads_its_risk_score():
    q = risk(5)
    reply = {"answers": {"risk": {"type": "score", "score": 3.6}}}
    _, (a,) = decide(httpx.Response(200, json=reply), questions=[q])
    assert a.score == 3.6
