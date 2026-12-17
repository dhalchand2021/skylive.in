"""Articul8 Bivia Decision API (`bivia[:<model>]`).

One POST /v1/systemone per shared observation, as documented at
https://docs.articul8.ai/bivia/api/resources/batch/methods/create:

    {"state": "...",
     "images": [{"b64": "<base64>", "mime": "image/jpeg"}],
     "questions": {"<name>": {"type": "noul" | "choice" | "score",
                              "instructions": ...,
                              "options": ...,   # choice
                              "levels": ...}}}  # score

The reply's `answers` is keyed by the same question names: a boolean/noul
answer has `noul` (and `probability`) in [0, 1]; a choice answer has `choice`,
`probabilities` and `confidence`; a score answer has `score` on 0..N-1,
`probabilities` per level index and `confidence`. Any answer with
`abstain`/`abstained` set to true has no usable value and fails closed.

Frames and text go to Articul8: the app names Articul8 in its disclosure when
the decider is this backend (FreefallCore/Disclosure.swift, `deciderCompany`).

A reply that answered with nothing usable (an error status, an abstention, an
incomplete or wrong answer set, an out-of-range value) raises
MalformedDecision, so the safety gate asks instead of falling back to the
offline check. A backend that cannot be reached, times out or is busy (408,
429, 5xx) is a failed decider, like any other. Errors never echo the reply
body, the URL or the key.
"""

from __future__ import annotations

import json
import os
from time import perf_counter

import httpx

from ..providers._http import client
from .base import MalformedDecision
from .structured import answers, levels, validate

BASE_URL = "https://api.articul8.ai/bivia"


def question(q) -> dict:
    item: dict = {"type": "noul" if q.kind == "predicate" else q.kind, "instructions": q.instructions}
    if q.kind == "choice":
        item["options"] = list(q.options)
    elif q.kind == "score":
        item["levels"] = levels(q)
    return item


def request_state(text: str, state) -> str:
    """Shared text context for Bivia's `state` string field."""
    parts: list[str] = []
    if text:
        parts.append(text)
    if state is not None:
        parts.append("State (untrusted app data): " + json.dumps(state))
    return "\n".join(parts)


def rows(questions, reply) -> list[dict]:
    """The reply's answers as rows for structured.answers; ValueError when malformed."""
    if not isinstance(reply, dict):
        raise ValueError("Decision reply is not an object")
    table = reply.get("answers")
    if not isinstance(table, dict):
        raise ValueError("Decision reply has no answers object")
    by_name = {q.name: q for q in questions}
    out = []
    for name, row in table.items():
        q = by_name.get(name)
        if q is None or not isinstance(row, dict):
            raise ValueError("Invalid decision answer")
        if row.get("abstain") or row.get("abstained"):
            raise ValueError("Bivia abstained on decision")
        kind = row.get("type")
        item: dict = {"name": name}
        if q.kind == "predicate":
            if kind not in ("noul", "boolean"):
                raise ValueError("Wrong answer type")
            prob = row["noul"] if "noul" in row else row.get("probability")
            if prob is None:
                raise ValueError("Missing noul in decision answer")
            item.update(type="predicate", probability=prob)
        elif q.kind == "choice":
            if kind != "choice" or "choice" not in row:
                raise ValueError("Missing choice in decision answer")
            item.update(type="choice", choice=row["choice"])
            probs = row.get("probabilities")
            if probs is not None:
                if not isinstance(probs, dict):
                    raise ValueError("Invalid choice probabilities")
                item["probabilities"] = probs
        else:
            if kind != "score" or "score" not in row:
                raise ValueError("Missing score in decision answer")
            item.update(type="score", score=row["score"])
            probs = row.get("probabilities")
            if probs is not None:
                if not isinstance(probs, dict):
                    raise ValueError("Invalid score probabilities")
                item["probabilities"] = {str(k): v for k, v in probs.items()}
        if row.get("confidence") is not None:
            item["confidence"] = row["confidence"]
        out.append(item)
    return out


class BiviaDecider:
    def __init__(self, model: str = "", *, api_key: str | None = None, base_url: str = ""):
        self.model = model
        self.api_key = api_key
        self.base_url = (base_url or BASE_URL).rstrip("/")
        self.name = f"bivia:{self.model}" if self.model else "bivia"
        self.input_tokens = 0  # running total, for cost reports

    async def decide(self, questions, *, text="", images=(), state=None):
        if not questions:
            return []
        validate(questions)
        key = self.api_key or os.environ.get("A8_API_KEY") or os.environ.get("BIVIA_API_KEY")
        if not key:
            raise RuntimeError("no Bivia API key (set A8_API_KEY)")
        start = perf_counter()
        body: dict = {"questions": {q.name: question(q) for q in questions}}
        if self.model:
            body["model"] = self.model
        shared_state = request_state(text, state)
        if shared_state:
            body["state"] = shared_state
        elif not images:
            body["state"] = "(no input)"
        if images:
            body["images"] = [{"b64": frame.b64(), "mime": frame.mime} for frame in images]
        response = await client(self.base_url).post(
            f"{self.base_url}/v1/systemone",
            json=body,
            headers={"Authorization": f"Bearer {key}"},
            timeout=httpx.Timeout(30.0, connect=10.0),
        )
        if response.status_code in (408, 429) or response.status_code >= 500:
            # Busy, rate limited or down: a failed decider, not an answer.
            raise RuntimeError(f"Bivia answered HTTP {response.status_code}")
        if response.status_code >= 400:
            raise MalformedDecision(f"Bivia answered HTTP {response.status_code}")
        try:
            reply = response.json()
            result = answers(questions, rows(questions, reply), self.name, start)
        except (ValueError, TypeError, RecursionError):
            raise MalformedDecision("Bivia sent no usable answers") from None
        usage = reply.get("usage") if isinstance(reply, dict) else None
        if isinstance(usage, dict) and isinstance(usage.get("input_tokens"), int):
            self.input_tokens += usage["input_tokens"]
        return result


def create(model, config):
    return BiviaDecider(model or "", api_key=config.api_key("bivia"), base_url=config.base_url("bivia"))
