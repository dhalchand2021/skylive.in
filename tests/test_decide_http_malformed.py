"""Malformed HTTP decision responses in JevDecider and OpenAIDecisions raise ValueError."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from unittest.mock import patch

import httpx
import pytest

from freefall.decide.base import Question
from freefall.decide.jev import JevDecider
from freefall.decide.openai_decisions import OpenAIDecisions

Q = Question("done", "predicate", "Is it done?")


@contextmanager
def _mock_http(payload):
    def handler(_req):
        if isinstance(payload, bytes):
            return httpx.Response(200, content=payload, headers={"content-type": "application/json"})
        return httpx.Response(200, json=payload)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    with (
        patch("httpx.AsyncClient", return_value=client),
        patch("freefall.decide.openai_decisions.client", return_value=client),
    ):
        try:
            yield
        finally:
            asyncio.run(client.aclose())


@pytest.mark.parametrize(
    "payload",
    [
        [],
        b"null",
        {},
        {"answers": []},
        {"answers": {"done": "not-a-dict"}},
        {"answers": {"done": {"noul": 0.5}}},
        {"answers": {"done": {"type": "noul"}}},
    ],
)
def test_jev_malformed_response_raises_value_error(payload):
    with _mock_http(payload):
        with pytest.raises(ValueError):
            asyncio.run(JevDecider(api_key="test").decide([Q]))


@pytest.mark.parametrize("payload", [[], b"null", {}, {"answers": "bad"}])
def test_openai_decisions_malformed_response_raises_value_error(payload):
    with _mock_http(payload):
        with pytest.raises(ValueError):
            asyncio.run(OpenAIDecisions(api_key="test").decide([Q]))


def test_jev_noul_keeps_confidence_and_handles_row_with_name():
    q_score = Question("risk", "score", "Risk?", levels=5)
    payload = {
        "answers": {
            "done": {
                "name": "done",
                "type": "noul",
                "noul": 0.85,
                "confidence": 0.9,
            },
            "risk": {
                "name": "risk",
                "type": "score",
                "score": 2,
            },
        }
    }
    with _mock_http(payload):
        done_ans, risk_ans = asyncio.run(JevDecider(api_key="test").decide([Q, q_score]))
    assert done_ans.probability == 0.85
    assert done_ans.confidence == 0.9
    assert risk_ans.score == 2.0
