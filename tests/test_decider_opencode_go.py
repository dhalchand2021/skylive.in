"""OpenCode Go decision models (Jev, Gemini Decision, GPT-6 Luna Decision)
through Go's OpenAI Decisions-compatible endpoint."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from freefall.cli import _vendor_has_key
from freefall.config import Config
from freefall.decide import get_decider
from freefall.decide.base import Question
from freefall.decide.opencode_go import OpenCodeGoDecisions
from freefall.providers.base import Frame, ProviderError

KEY = "oc_go_decision_secret_0000_not_real"
FRAME = Frame(b"jpg-bytes", 2, 1, 0.0)
QUESTIONS = [
    Question("done", "predicate", "Open?"),
    Question("target", "choice", "Which?", ["a", "b"]),
    Question("risk", "score", "Risk?", levels=3),
]


def cfg_with(monkeypatch, **env):
    for name in ("OPENCODE_API_KEY", "OPENCODE_GO_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    return Config()


def test_spec_builds_a_go_decider(mock_go, monkeypatch):
    seen = mock_go(lambda r: httpx.Response(200, json={"answers": []}))
    d = get_decider("opencode-go:jev-1.14", cfg_with(monkeypatch, OPENCODE_API_KEY=KEY))
    assert isinstance(d, OpenCodeGoDecisions) and d.name == "opencode-go:jev-1.14"
    assert d.base_url == "https://opencode.ai/inference/go/openai/v1"
    assert get_decider("opencode-go:jev", cfg_with(monkeypatch, OPENCODE_API_KEY=KEY)).model == "jev-1.14"
    assert get_decider("opencode-go:", cfg_with(monkeypatch, OPENCODE_API_KEY=KEY)).model == "jev-1.14"
    assert get_decider("opencode-go:gemini-decision-1", Config()).model == "gemini-decision-1"
    assert get_decider("opencode-go:gpt-6-luna-decision", Config()).model == "gpt-6-luna-decision"
    assert seen == []


@pytest.fixture
def mock_go(monkeypatch):
    seen = []

    def install(handler):
        def wrapped(request):
            seen.append(request)
            return handler(request)

        c = httpx.AsyncClient(transport=httpx.MockTransport(wrapped))
        monkeypatch.setattr("freefall.decide.opencode_go.client", lambda base_url="": c)
        return seen

    return install


def test_decisions_request_and_answers(monkeypatch):
    seen = []

    def handle(request):
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "answers": [
                    {"name": "risk", "type": "score", "score": 1.25},
                    {"name": "target", "type": "choice", "choice": "a", "probabilities": {"a": 0.8, "b": 0.2}},
                    {"name": "done", "type": "predicate", "probability": 0.3},
                ]
            },
        )

    c = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    monkeypatch.setattr("freefall.decide.opencode_go.client", lambda base_url="": c)
    cfg = cfg_with(monkeypatch, OPENCODE_API_KEY=KEY)
    result = asyncio.run(
        get_decider("opencode-go:jev-1.14", cfg).decide(QUESTIONS, text="test", state={"a": 1}, images=[FRAME])
    )

    (request,) = seen
    assert request.url == httpx.URL("https://opencode.ai/inference/go/openai/v1/decisions")
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert "x-opencode-session" not in request.headers  # decision models do not need it
    body = json.loads(request.content)
    assert body["model"] == "jev-1.14"
    assert body["input"][0]["content"][0] == {"type": "input_text", "text": "test"}
    assert body["input"][0]["content"][1] == {"type": "input_json", "data": {"a": 1}}
    assert body["input"][0]["content"][2]["type"] == "input_image"
    assert body["questions"][0] == {"name": "done", "type": "predicate", "instructions": "Open?"}
    assert body["questions"][1]["choices"] == [{"value": "a"}, {"value": "b"}]
    assert len(body["questions"][2]["levels"]) == 3
    assert result[0].probability == 0.3 and result[0].backend == "opencode-go:jev-1.14"
    assert result[1].probabilities == {"a": 0.8, "b": 0.2}
    assert result[2].score == 1.25 and result[0].latency_ms >= 0


def test_an_unexpected_reply_is_a_clean_provider_error(mock_go, monkeypatch):
    d = get_decider("opencode-go:jev-1.14", cfg_with(monkeypatch, OPENCODE_API_KEY=KEY))
    for reply in (
        httpx.Response(200, json={"oops": 1}),
        httpx.Response(200, content=b"not json"),
        httpx.Response(200, json={"answers": [{"name": "done", "type": "predicate"}]}),
    ):
        mock_go(lambda r, reply=reply: reply)
        with pytest.raises(ProviderError) as exc:
            asyncio.run(d.decide(QUESTIONS[:1]))
        assert "opencode-go:jev-1.14" in str(exc.value)


def test_no_questions_makes_no_request(mock_go, monkeypatch):
    seen = mock_go(lambda r: httpx.Response(200, json={"answers": []}))
    d = get_decider("opencode-go:jev-1.14", cfg_with(monkeypatch, OPENCODE_API_KEY=KEY))
    assert asyncio.run(d.decide([])) == [] and seen == []


def test_missing_key_is_a_clear_error_before_any_request(mock_go, monkeypatch):
    seen = mock_go(lambda r: httpx.Response(200, json={"answers": []}))
    d = get_decider("opencode-go:jev-1.14", cfg_with(monkeypatch))
    with pytest.raises(ProviderError) as exc:
        asyncio.run(d.decide(QUESTIONS[:1]))
    assert "OPENCODE_API_KEY" in str(exc.value) and seen == []


def test_key_can_come_from_opencode_go_api_key_and_is_checked_by_doctor(monkeypatch):
    _clear(monkeypatch)
    spec = "opencode-go:jev-1.14"
    cfg = Config()
    assert not _vendor_has_key(cfg, spec)
    monkeypatch.setenv("OPENCODE_GO_API_KEY", "go-only")
    assert _vendor_has_key(cfg, spec)


def test_base_url_override_and_errors_never_carry_the_key(monkeypatch):
    seen = []

    def handle(request):
        seen.append(request)
        return httpx.Response(401, json={"error": {"message": f"Invalid credential: {KEY}"}})

    c = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    monkeypatch.setattr("freefall.decide.opencode_go.client", lambda base_url="": c)
    cfg = cfg_with(monkeypatch, OPENCODE_API_KEY=KEY, FREEFALL_OPENCODE_GO_BASE_URL="http://127.0.0.1:9998/v1/")
    d = get_decider("opencode-go:jev", cfg)
    with pytest.raises(ProviderError) as exc:
        asyncio.run(d.decide(QUESTIONS[:1]))
    assert seen[0].url == httpx.URL("http://127.0.0.1:9998/v1/decisions")
    assert "HTTP 401" in str(exc.value) and KEY not in str(exc.value)


def _clear(monkeypatch):
    for name in ("OPENCODE_API_KEY", "OPENCODE_GO_API_KEY"):
        monkeypatch.delenv(name, raising=False)
