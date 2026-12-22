"""The http: decider — a local typed-decision model over loopback HTTP (#1461).

All offline: httpx.MockTransport stands in for the server. Refusals happen
before any connection; malformed, empty or wrong-typed replies fail closed
through MalformedDecision; a screenshot-only question raises (text only).
"""

import asyncio
import json

import httpx
import pytest

import freefall.decide.http_decider as http_decider
from freefall.config import Config, ConfigError, load_config
from freefall.decide import base as dq
from freefall.decide import get_decider
from freefall.decide.base import MalformedDecision
from freefall.safety import egress
from freefall.types import Frame
from brain_host import as_brain_host

URL = "http://127.0.0.1:8787/decide"
FRAME = Frame(b"jpg", 4, 2, 0.0)


@pytest.fixture(autouse=True)
def _mac_brain(monkeypatch):
    # The gate below names macOS: the brain reads key names like a Mac on
    # every runner (tests/conftest.py).
    as_brain_host(monkeypatch, "macos")


@pytest.fixture
def mock(monkeypatch):
    seen = []

    def install(handler):
        def wrapped(request):
            seen.append(request)
            return handler(request)

        c = httpx.AsyncClient(transport=httpx.MockTransport(wrapped))
        monkeypatch.setattr(http_decider, "client", lambda base_url="": c)
        return seen

    return install


def decide(decider, questions, **kw):
    return asyncio.run(decider.decide(questions, **kw))


def test_http_decider_answers_over_loopback(mock):
    seen = mock(
        lambda r: httpx.Response(
            200,
            json={
                "answers": [
                    {"name": "risk", "type": "score", "score": 4},
                    {"name": "step_done", "type": "predicate", "probability": 0.9},
                ]
            },
        )
    )
    d = get_decider(f"http:{URL}", Config())
    assert d.text_only is True
    out = decide(d, [dq.risk(5), dq.step_done()], text="Proposed action: press Send", state={"app": "Mail"})
    assert [str(r.url) for r in seen] == [URL]
    body = json.loads(seen[0].content)
    assert body["text"] == "Proposed action: press Send" and body["state"] == {"app": "Mail"}
    assert [q["name"] for q in body["questions"]] == ["risk", "step_done"]
    assert body["questions"][0]["type"] == "score" and body["questions"][0]["levels"] == 5
    assert body["questions"][1]["type"] == "predicate"
    assert not any(k.lower() == "authorization" for k in seen[0].headers)
    assert (out[0].name, out[0].score) == ("risk", 4.0)
    assert (out[1].name, out[1].probability) == ("step_done", 0.9)
    assert out[0].backend == f"http:{URL}"


def test_http_decider_choice_answer(mock):
    mock(
        lambda r: httpx.Response(
            200,
            json={
                "answers": [
                    {
                        "name": "target",
                        "type": "choice",
                        "choice": "Save",
                        "probabilities": {"Save": 0.8, "Cancel": 0.2},
                    }
                ]
            },
        )
    )
    d = get_decider(f"http:{URL}", Config())
    out = decide(d, [dq.target(["Save", "Cancel"])], text="user said 'the save one'")
    assert out[0].choice == "Save" and out[0].probabilities == {"Save": 0.8, "Cancel": 0.2}


@pytest.mark.parametrize(
    "url",
    [
        "http://8.8.8.8:8787/decide",  # a public host
        "https://decider.example.com/decide",
        "http://192.168.1.20:9000/decide",  # LAN is still off this Mac
        "ftp://127.0.0.1/x",
        "file:///tmp/decide",
        "http://user:pw@127.0.0.1:8787/decide",  # credentials in the URL
        "//127.0.0.1:8787/decide",
        "",
        "not a url",
    ],
)
def test_http_decider_refuses_the_url_before_any_connection(url):
    with pytest.raises(ValueError) as exc:
        get_decider(f"http:{url}", Config())
    assert not url or url not in str(exc.value)


@pytest.mark.parametrize(
    "url",
    [
        "http://8.8.8.8:8787/decide",
        "https://decider.example.com/decide",
        "http://192.168.1.20:9000/decide",
        "ftp://127.0.0.1/x",
        "http://user:pw@127.0.0.1:8787/decide",
        "",
    ],
)
def test_load_config_refuses_a_non_loopback_http_decider(tmp_path, monkeypatch, url):
    monkeypatch.delenv("FREEFALL_DECIDER", raising=False)
    path = tmp_path / "config.toml"
    path.write_text(f'decider = "http:{url}"\n', encoding="utf-8")
    with pytest.raises(ConfigError) as exc:
        load_config(path)
    assert not url or url not in str(exc.value)


def test_load_config_accepts_a_loopback_http_decider(tmp_path, monkeypatch):
    monkeypatch.delenv("FREEFALL_DECIDER", raising=False)
    path = tmp_path / "config.toml"
    path.write_text(f'decider = "http:{URL}"\n', encoding="utf-8")
    cfg = load_config(path)
    assert cfg.decider == f"http:{URL}"
    assert egress.is_local("decider", cfg.decider, cfg)
    assert not egress.is_local("decider", "http:http://8.8.8.8:8787/decide", cfg)


@pytest.mark.parametrize(
    "payload",
    [
        {"answers": [{"name": "risk", "type": "score", "score": 99}]},  # out of range
        {"answers": [{"name": "risk", "type": "predicate", "probability": 0.5}]},  # wrong type
        {"answers": [{"name": "other", "type": "score", "score": 1}]},  # missing the question
        {"answers": []},
        {"answers": "nope"},
        {"answers": [{"name": "risk", "type": "score", "score": "high"}]},
        {"nope": []},
    ],
)
def test_http_decider_malformed_replies_fail_closed(mock, payload):
    mock(lambda r: httpx.Response(200, json=payload))
    d = get_decider(f"http:{URL}", Config())
    with pytest.raises(MalformedDecision):
        decide(d, [dq.risk()], text="t")


def test_http_decider_non_json_reply_fails_closed(mock):
    mock(lambda r: httpx.Response(200, text="not json"))
    d = get_decider(f"http:{URL}", Config())
    with pytest.raises(MalformedDecision):
        decide(d, [dq.risk()], text="t")


def test_http_decider_http_error_fails_closed(mock):
    mock(lambda r: httpx.Response(503, json={"error": {"message": "model loading", "stack": "secret trace"}}))
    d = get_decider(f"http:{URL}", Config())
    with pytest.raises(MalformedDecision) as exc:
        decide(d, [dq.risk()], text="t")
    assert "503" in str(exc.value) and "secret trace" not in str(exc.value)


def test_http_decider_unreachable_is_a_failed_decider_not_malformed(mock):
    def boom(request):
        raise httpx.ConnectError("refused", request=request)

    mock(boom)
    d = get_decider(f"http:{URL}", Config())
    with pytest.raises(httpx.ConnectError):  # the gate reads this as "decider failed" -> offline floor
        decide(d, [dq.risk()], text="t")


def test_http_decider_a_screenshot_only_question_raises(mock):
    seen = mock(lambda r: httpx.Response(200, json={"answers": []}))
    d = get_decider(f"http:{URL}", Config())
    with pytest.raises(ValueError, match="text only"):
        decide(d, [dq.step_done()], images=[FRAME])
    assert seen == []  # refused before any connection


def test_gate_still_falls_back_to_the_offline_floor_when_the_server_is_down(mock):
    from freefall.commands import parse_line
    from freefall.safety.gate import SafetyGate

    def boom(request):
        raise httpx.ConnectError("refused", request=request)

    mock(boom)
    d = get_decider(f"http:{URL}", Config())
    v = asyncio.run(
        SafetyGate(d, platform="macos").check(parse_line("click 500 300"), None, "Task: open the weather app")
    )
    assert v.action == "allow" and "decider failed" in v.backend


def test_http_decider_frames_are_never_sent(mock):
    seen = mock(lambda r: httpx.Response(200, json={"answers": [{"name": "risk", "type": "score", "score": 0}]}))
    d = get_decider(f"http:{URL}", Config())
    out = decide(d, [dq.risk()], text="with a frame the model cannot see", images=[FRAME])
    assert out[0].score == 0
    body = json.loads(seen[0].content)
    assert "image" not in body and "images" not in body and "frame" not in body
