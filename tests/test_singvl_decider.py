"""Sing VL S1's native /v1/systemone interface (#1286). No server or model required."""

import asyncio
import base64
import json
from io import BytesIO
from unittest.mock import AsyncMock

import httpx
import pytest
from PIL import Image
from test_mcp_decide_label import QUESTION, session

from freefall import cli
from freefall.commands import parse_line
from freefall.config import Config, ConfigError
from freefall.decide import get_decider
from freefall.decide.base import MalformedDecision, risk, step_done, target
from freefall.safety import egress
from freefall.safety.gate import SafetyGate
from freefall.types import Frame


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.delenv("FREEFALL_SINGVL_BASE_URL", raising=False)


def frame(color):
    buf = BytesIO()
    Image.new("RGB", (4, 3), color).save(buf, "JPEG")
    return Frame(buf.getvalue(), 4, 3, 0)


def server(monkeypatch, response):
    seen = []

    def handle(request):
        seen.append(request)
        if isinstance(response, Exception):
            raise response
        return response

    http = httpx.AsyncClient(transport=httpx.MockTransport(handle), follow_redirects=True)
    monkeypatch.setattr("freefall.decide.singvl.client", lambda url: http)
    return seen


def test_singvl_cli_and_local_selection(monkeypatch):
    args = cli.build_parser().parse_args(["run", "--decider", "singvl", "--text", "read the heading"])
    cfg = Config(decider="local")
    assert cli._vendor_has_key(cfg, args.decider)
    assert egress.check("decider", args.decider, cfg) == "singvl"
    assert not egress.is_local("provider", "singvl", cfg)
    assert get_decider(args.decider, cfg).base_url == "http://127.0.0.1:8173/v1"
    monkeypatch.setenv("FREEFALL_SINGVL_BASE_URL", "http://[::1]:8174/v1/")
    assert get_decider("singvl", cfg).base_url == "http://[::1]:8174/v1"
    with pytest.raises(ConfigError):
        get_decider("singvl:another-checkpoint", cfg)


@pytest.mark.parametrize(
    "url",
    [
        "https://example.org/v1",
        "http://192.0.2.1:8173/v1",
        "http://localhost:8173/v1",
        "http://user:private@127.0.0.1/v1",
        "http://127.0.0.1/v1?key=private",
        "http://127.0.0.1/v1#private",
        "http://127.0.0.1/v1#",
        "http://127.0.0.1:bad/v1",
        "http://127.0.0.1:0/v1",
        "http://127.0.0.1:65536/v1",
        "http://[::1]:-2/v1",
        "file:///v1",
    ],
)
def test_only_loopback_even_when_explicitly_configured(monkeypatch, url):
    monkeypatch.setenv("FREEFALL_ALLOW_CLEARTEXT_BASE_URL", "1")
    cfg = Config(decider="singvl", base_urls={"singvl": url})
    assert not egress.is_local("decider", "singvl", cfg)
    with pytest.raises(ConfigError) as err:
        get_decider("singvl", cfg)
    assert "private" not in str(err.value)


def test_text_and_four_frames_keep_order_and_use_native_answers(monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "unused")
    reply = {
        "risk": {"type": "score", "score": 1.25, "probabilities": {"0": 0.0, "1": 0.75, "2": 0.25}},
        "target": {"type": "choice", "choice": "b", "probabilities": {"a": 0.1, "b": 0.9}},
        "step_done": {"type": "noul", "noul": 0.85},
    }
    seen = server(monkeypatch, httpx.Response(200, json={"answers": reply}))
    images = [frame(c) for c in ("red", "green", "blue", "black")]
    qs = [step_done(), target(["a", "b"]), risk(3)]
    rows = asyncio.run(get_decider("singvl").decide(qs, text="read", state={"page": 2}, images=images))
    assert [r.name for r in rows] == [q.name for q in qs]
    assert (rows[0].probability, rows[1].choice, rows[2].score) == (0.85, "b", 1.25)
    (request,) = seen
    assert str(request.url) == "http://127.0.0.1:8173/v1/systemone" and request.method == "POST"
    assert "authorization" not in request.headers and "x-api-key" not in request.headers
    body = json.loads(request.content)
    assert set(body) == {"images", "state", "questions"}
    assert body["state"] == {"text": "read", "context": {"page": 2}}
    assert body["questions"]["step_done"]["type"] == "noul"
    assert body["questions"]["target"]["criteria"] == {"a": "a", "b": "b"}
    assert len(body["questions"]["risk"]["criteria"]) == 3
    assert body["images"] == ["data:image/jpeg;base64," + base64.b64encode(f.jpeg).decode() for f in images]


def test_image_only_text_only_and_local_limits(monkeypatch):
    seen = server(monkeypatch, httpx.Response(200, json={"answers": {"step_done": {"type": "noul", "noul": 0.8}}}))
    d = get_decider("singvl")
    image = frame("blue")
    assert asyncio.run(d.decide([], images=[image])) == []
    with pytest.raises(ValueError, match="four"):
        asyncio.run(d.decide([step_done()], images=[image] * 5))
    assert not seen
    assert asyncio.run(d.decide([step_done()], images=[image]))[0].probability == 0.8
    assert asyncio.run(d.decide([step_done()], text="read"))[0].probability == 0.8
    first, second = [json.loads(r.content) for r in seen]
    assert first["state"] == {} and len(first["images"]) == 1
    assert "images" not in second


def test_mcp_decide_can_use_a_frame_without_text(monkeypatch):
    seen = server(monkeypatch, httpx.Response(200, json={"answers": {"q": {"type": "noul", "noul": 0.75}}}))

    async def run():
        s = session(Config(decider="singvl"))
        s.emit = AsyncMock()
        try:
            answers = await s.call("decide", questions=[QUESTION])
            assert answers[0]["probability"] == 0.75
        finally:
            await s.close()

    asyncio.run(run())
    (request,) = seen
    body = json.loads(request.content)
    assert body["state"] == {} and len(body["images"]) == 1


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(307, headers={"location": "https://example.org/private"}),
        httpx.Response(422, text="private request"),
        httpx.Response(500, text="private request"),
        httpx.Response(200, text="private request"),
        httpx.Response(200, json={"answers": {}}),
        httpx.Response(200, json={"answers": {"risk": {"score": 0}}}),
        httpx.Response(200, json={"answers": {"risk": {"type": "noul", "noul": 0}}}),
        httpx.Response(200, json={"answers": {"risk": {"type": "score", "score": False}}}),
        httpx.Response(200, json={"answers": {"risk": {"type": "score", "score": 9}}}),
        httpx.Response(200, content=b'{"answers":{"risk":{"type":"score","score":NaN}}}'),
    ],
)
def test_bad_risk_reply_asks_without_following_redirects_or_echoing_data(monkeypatch, response):
    seen = server(monkeypatch, response)
    d = get_decider("singvl")
    with pytest.raises(MalformedDecision) as err:
        asyncio.run(d.decide([risk()], text="read"))
    assert "private" not in str(err.value) and "127.0.0.1" not in str(err.value)
    verdict = asyncio.run(SafetyGate(d).check(parse_line("click 500 300"), None, "Task: open the weather app"))
    assert verdict.action == "confirm" and verdict.risk is None
    assert len(seen) == 2


def test_unreachable_server_keeps_the_offline_check(monkeypatch):
    server(monkeypatch, httpx.ConnectError("unavailable"))
    gate = SafetyGate(get_decider("singvl"))
    verdict = asyncio.run(gate.check(parse_line("click 500 300"), None, "Task: send the payment"))
    assert verdict.action == "confirm" and verdict.backend == "local (decider failed: ConnectError)"
