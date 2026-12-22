"""Offline tests for the loopback HTTP decider (`http:<url>`)."""

from __future__ import annotations

import asyncio
import json
from unittest.mock import patch

import httpx
import pytest
from brain_host import as_brain_host

from freefall.cli import _key_vendor
from freefall.commands import parse_line
from freefall.config import Config, ConfigError, load_config
from freefall.decide import Question, get_decider
from freefall.decide.base import MalformedDecision
from freefall.safety import egress
from freefall.safety.gate import SafetyGate


def _mock_client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_http_decider_answers_predicate_choice_and_score():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "answers": [
                    {"name": "addressed", "type": "predicate", "probability": 0.9},
                    {
                        "name": "step_done",
                        "type": "choice",
                        "choice": "done",
                        "probabilities": {"done": 0.85, "continue": 0.15},
                    },
                    {"name": "risk", "type": "score", "score": 3},
                ]
            },
        )

    decider = get_decider("http:http://127.0.0.1:8001/decide")
    questions = [
        Question("addressed", "predicate", "Is the user talking to the agent?"),
        Question("step_done", "choice", "Is the step done?", options=["done", "continue"]),
        Question("risk", "score", "Risk level?", levels=5),
    ]

    async def run():
        async with _mock_client(handler) as c:
            with patch("freefall.decide.http_decider.client", return_value=c):
                return await decider.decide(questions, text="click send", state={"app": "Mail"})

    ans = asyncio.run(run())
    assert seen["url"] == "http://127.0.0.1:8001/decide"
    assert seen["body"]["text"] == "click send"
    assert seen["body"]["state"] == {"app": "Mail"}
    assert [q["name"] for q in seen["body"]["questions"]] == ["addressed", "step_done", "risk"]
    assert ans[0].probability == pytest.approx(0.9)
    assert ans[1].choice == "done"
    assert ans[2].score == pytest.approx(3.0)
    assert all(a.backend == "http" for a in ans)


@pytest.mark.parametrize(
    "spec",
    [
        "http:http://example.com/decide",
        "http:https://10.0.0.5:8001/decide",
        "http:ftp://127.0.0.1:8001/decide",
        "http:http://user:pass@127.0.0.1:8001/decide",
        "http:",
    ],
)
def test_non_loopback_and_invalid_urls_are_refused(tmp_path, spec):
    with pytest.raises(ValueError):
        get_decider(spec)

    cfg_path = tmp_path / "freefall.toml"
    cfg_path.write_text(f'decider = "{spec}"\n', encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(cfg_path)

    assert not egress.is_local("decider", spec, Config())


def test_loopback_variants_and_no_key_needed():
    for spec in (
        "http:http://127.0.0.1:8001/decide",
        "http:http://localhost:8001/decide",
        "http:http://[::1]:8001/decide",
        "http://127.0.0.1:8001/decide",
    ):
        d = get_decider(spec)
        assert d.url.startswith("http://")
        assert _key_vendor(spec) is None
        assert egress.is_local("decider", spec, Config())


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (500, b"secret-server-traceback"),
        (200, b"not json"),
        (200, b"{}"),
        (200, json.dumps({"answers": [{"name": "risk", "type": "predicate", "probability": 0.1}]}).encode()),
        (200, json.dumps({"answers": [{"name": "risk", "type": "score", "score": 99}]}).encode()),
    ],
)
def test_malformed_reply_raises_and_gate_fails_closed(monkeypatch, status, body):
    as_brain_host(monkeypatch, "macos")
    decider = get_decider("http:http://127.0.0.1:8001/decide")

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, content=body)

    async def run():
        async with _mock_client(handler) as c:
            with patch("freefall.decide.http_decider.client", return_value=c):
                with pytest.raises(MalformedDecision) as exc_info:
                    await decider.decide([Question("risk", "score", "Risk?", levels=5)], text="click 10 10")
                assert "secret-server-traceback" not in str(exc_info.value)
                assert "127.0.0.1" not in str(exc_info.value)

                gate = SafetyGate(decider, platform="macos")
                v = await gate.check(parse_line("click 10 10"))
                assert v.action == "confirm"

    asyncio.run(run())


def test_screenshot_only_raises_and_timeout_falls_back_to_local(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    decider = get_decider("http:http://127.0.0.1:8001/decide")
    assert decider.text_only is True

    with pytest.raises(ValueError, match="text only"):
        asyncio.run(decider.decide([Question("risk", "score", "Risk?", levels=5)], images=[b"png"]))

    def timeout_handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    async def run_timeout():
        async with _mock_client(timeout_handler) as c:
            with patch("freefall.decide.http_decider.client", return_value=c):
                gate = SafetyGate(decider, platform="macos")
                v = await gate.check(parse_line('type "send the payment now"'))
                assert v.action == "confirm" and v.backend.startswith("local")

    asyncio.run(run_timeout())
