"""Loopback HTTP typed-decision backend (`http:<url>`).

POSTs the same JSON question set as `structured` to a local classifier server
and validates replies with `structured._rows` / `structured.answers`. Reads text
and state only; refuses non-loopback hosts, redirects, and malformed replies.
"""

from __future__ import annotations

from time import perf_counter

from ..config import check_http_decider_url
from ..providers._http import client
from .base import MalformedDecision
from .structured import _rows, answers, question_payload, validate


class HttpDecider:
    text_only = True

    def __init__(self, url: str):
        self.url = check_http_decider_url(url)
        self.name = "http"

    async def decide(self, questions, *, text="", images=(), state=None):
        if not questions:
            return []
        validate(questions)
        if images and not text and not state:
            raise ValueError("HTTP decider reads text only and got only a screenshot")
        start = perf_counter()
        body = question_payload(questions, text=text, state=state)
        response = await client(self.url).post(self.url, json=body, timeout=10, follow_redirects=False)
        if response.status_code >= 400:
            raise MalformedDecision(f"HTTP decider answered HTTP {response.status_code}")
        try:
            return answers(questions, _rows(response.text), self.name, start)
        except (ValueError, KeyError, TypeError, RecursionError):
            raise MalformedDecision("HTTP decider sent no usable answers") from None


def create(spec_rest, config):
    return HttpDecider(spec_rest)
