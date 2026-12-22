"""A decider that answers 200 with a body it cannot read fails closed.

The gate treats a backend that could not be reached as a failed decider and
falls back to the offline keyword check. A backend that answered, with
nothing usable, must instead raise MalformedDecision so the gate asks.
Every network peer here is a fake server on 127.0.0.1.
"""

from __future__ import annotations

import asyncio
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from freefall.commands import Command
from freefall.decide.base import MalformedDecision, Question
from freefall.decide.jev import JevDecider
from freefall.decide.openai_decisions import OpenAIDecisions
from freefall.decide.structured import StructuredDecider, answers
from freefall.safety.gate import SafetyGate

from brain_host import as_brain_host

RISK = [Question("risk", "predicate", "how risky is this action")]


class _Reply(BaseHTTPRequestHandler):
    """Answers every POST with `server.body` and 200."""

    def do_POST(self):
        self.rfile.read(int(self.headers.get("content-length") or 0))
        body = self.server.body
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Reply)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()


def url(srv) -> str:
    return f"http://127.0.0.1:{srv.server_address[1]}/v1"


def decide(decider):
    return asyncio.run(decider.decide(RISK))


@pytest.mark.parametrize(
    "body",
    [
        b"<html>502 Bad Gateway</html>",
        b'{"answers": 5}',
        b'["answers"]',
        b'{"ok": true}',
        b"",
    ],
    ids=["not-json", "answers-not-a-list", "body-is-a-list", "no-answers-key", "empty-body"],
)
def test_decisions_api_reply_that_is_not_an_answers_object_is_malformed(server, body):
    server.body = body
    decider = OpenAIDecisions(api_key="k", base_url=url(server))
    with pytest.raises(MalformedDecision) as caught:
        decide(decider)
    # The message never carries the reply body or the URL.
    assert "502" not in str(caught.value)
    assert "127.0.0.1" not in str(caught.value)


@pytest.mark.parametrize("body", [b"<html>502 Bad Gateway</html>", b'{"answers": 5}'])
def test_system_one_reply_that_is_not_an_answers_object_is_malformed(server, body):
    server.body = body
    decider = JevDecider("jev-latest", api_key="k", base_url=url(server))
    with pytest.raises(MalformedDecision):
        decide(decider)


class _Stub:
    """Streams `text` back the way a provider hands a reply over."""

    name = "stub:test"

    def __init__(self, text):
        self.text = text

    async def stream(self, messages, *, images=(), tools=(), max_tokens=800):
        for i in range(0, len(self.text), 8):
            yield self.text[i : i + 8]


@pytest.mark.parametrize(
    "text",
    [
        "I cannot answer that.",
        '{"answers": [{"name": "risk", "type": "predicate", "probability": "high"}]}',
        '{"answers": [{"name": "risk", "type": "predicate", "probability": 4}]}',
        '{"answers": [{"type": "predicate", "probability": 0.1}]}',
        '{"answers": {}}',
    ],
    ids=["not-json", "probability-is-text", "probability-out-of-range", "no-name", "answers-not-a-list"],
)
def test_structured_reply_that_is_not_a_complete_answer_set_is_malformed(text):
    with pytest.raises(MalformedDecision):
        decide(StructuredDecider(_Stub(text)))


def test_a_well_formed_answer_still_parses():
    rows = [{"name": "risk", "type": "predicate", "probability": 0.25}]
    [answer] = answers(RISK, rows, "test", 0.0)
    assert answer.probability == 0.25


def test_the_gate_asks_on_a_malformed_reply_instead_of_using_the_offline_check(server, monkeypatch):
    as_brain_host(monkeypatch, "macos")
    # `key q` is a quit: the offline check scores it 0.0, so a malformed reply
    # read as a failed decider would approve it silently.
    server.body = b"<html>502 Bad Gateway</html>"
    decider = OpenAIDecisions(api_key="k", base_url=url(server))
    gate = SafetyGate(decider=decider, platform="macos")
    score, _ms, backend = asyncio.run(
        gate.risk(Command("key", {"key": "q"}, "key q", 0), None, "task: tidy the desktop")
    )
    assert "malformed reply" in backend, backend
    assert "decider failed" not in backend, backend
    assert score != 0.0
