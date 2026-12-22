"""A local typed-decision model over loopback HTTP (`http:<url>`).

POSTs the same question set `structured` builds — names, kinds,
instructions, options/levels, plus the text and state — to a loopback URL
and reads `{"answers": [...]}` back through the same validation, so no new
rules exist: a malformed, incomplete or wrong-typed reply fails closed
through MalformedDecision exactly like the other backends. A server that
cannot be reached or times out is a failed decider, like any other
backend, and the gate falls back to the offline check.

Loopback only, via the shared `check_loopback_url` / `_is_loopback` rule
`whisper-local` and the browser lane share: anything that is not http(s)
on this computer is refused at config load and again before any
connection, a URL may not carry credentials, and the pooled client does
not trust proxy environment variables for a loopback host. No key is
sent or read and errors never echo the reply body or the URL.

Text only, like `nemotron`: frames never go to the server — a question
with nothing but a screenshot raises, and `text_only` makes the safety
gate keep its offline check as a floor (this decider cannot see what a
pixel click lands on either).
"""

from time import perf_counter

from ..config import check_loopback_url
from ..providers._http import client
from .base import MalformedDecision
from .structured import answers, validate


class HttpDecider:
    text_only = True

    def __init__(self, url: str):
        self.url = check_loopback_url(url, what="the http: decider URL")
        self.name = f"http:{self.url}"

    async def decide(self, questions, *, text="", images=(), state=None):
        if not questions:
            return []
        validate(questions)
        if images and not text and not state:
            raise ValueError("the http: decider reads text only and got only a screenshot")
        start = perf_counter()
        body = {
            "text": text,
            "state": state,
            "questions": [
                {
                    "name": q.name,
                    "type": q.kind,
                    "instructions": q.instructions,
                    "options": q.options,
                    "levels": (q.levels or 5) if q.kind == "score" else None,
                }
                for q in questions
            ],
        }
        response = await client(self.url).post(self.url, json=body, timeout=10, follow_redirects=False)
        if response.status_code >= 400:
            raise MalformedDecision(f"the http: decider answered HTTP {response.status_code}")
        try:
            rows = response.json()["answers"]
            return answers(questions, rows, self.name, start)
        except (ValueError, TypeError, KeyError, RecursionError):
            # JSONDecodeError is a ValueError; so is every shape check.
            raise MalformedDecision("the http: decider sent no usable answers") from None


def create(url, config):
    return HttpDecider(url)
