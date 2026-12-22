"""Generic loopback typed-decision server (`http[:<model>]`, #1461).

Talks the Jev System One wire (POST /v1/systemone) to a server the user runs
on this Mac — Laya's `laya-serve` is the motivating example, but any server
answering predicate/choice/score questions in that shape works. Loopback
only: a non-loopback base URL is refused before any connection (the same
rule as `whisper-local`). Text only, like `nemotron`: frames are never sent,
so a screenshot-only question fails and the safety gate keeps its offline
floor. A malformed reply raises MalformedDecision (fail closed: the gate
asks). An unreachable server (transport error) falls back per-call to the
`local` heuristic decider (see `_FallbackDecider`) and logs the downgrade;
the configured name is kept so logs show which decider was configured.
No key is sent or read, and errors never echo the reply body or the URL.

`noul` note: Laya's Jev-shaped answers carry `{"type": "noul", "noul": p}`
where p is P(true) (semantic option order [false, true]) — exactly what
`jev.systemone_answers` already maps to Freefall's predicate probability.
"""

import logging
from time import perf_counter
from urllib.parse import urlsplit

import httpx

from ..config import _is_loopback
from ..providers._http import client
from .base import Answer, MalformedDecision, Question
from .jev import systemone_answers, systemone_questions
from .structured import validate

MODEL = "laya"


class HttpDecider:
    text_only = True

    def __init__(self, model: str = MODEL, *, base_url: str = "http://127.0.0.1:8199/v1") -> None:
        self.model = model or MODEL
        self.base_url = base_url.rstrip("/")
        host = urlsplit(self.base_url).hostname
        if not _is_loopback(host):
            raise ValueError("http decider URL must be loopback (127.0.0.1 or ::1)")
        self.name = f"http:{self.model}"

    async def decide(
        self, questions: list[Question], *, text: str = "", images: tuple = (), state: dict | None = None
    ) -> list[Answer]:
        if not questions:
            return []
        validate(questions)
        if images and not text and not state:
            raise ValueError("http decider reads text only and got only a screenshot")
        start = perf_counter()
        body = {
            "model": self.model,
            "state": {"text": text, "context": state or {}},
            "questions": systemone_questions(questions),
        }
        response = await client(self.base_url).post(f"{self.base_url}/systemone", json=body, timeout=10)
        if response.status_code >= 400:
            raise MalformedDecision(f"http decider answered HTTP {response.status_code}")
        try:
            return systemone_answers(questions, response.json(), self.name, start)
        except (ValueError, RecursionError):
            raise MalformedDecision("http decider sent no usable answers") from None


class _FallbackDecider:
    """http decider with an offline floor: if the loopback server is
    unreachable (connection refused / timeout), answer with `local`
    heuristics instead of failing every safety check. Only transport
    failures fall back: a malformed reply (MalformedDecision), a
    contract violation (ValueError: screenshot-only, bad questions) and
    cancellation all still propagate, so the safety gate keeps failing
    closed on anything the server actually answered wrongly. The
    fallback is per-call, so the server is used again as soon as it is
    back. `base_url`/`model` proxy the primary so registry callers see
    the same surface as a bare HttpDecider."""

    def __init__(self, primary: HttpDecider, fallback) -> None:
        self.primary = primary
        self.fallback = fallback
        self.name = primary.name
        self.text_only = True

    @property
    def base_url(self) -> str:
        return self.primary.base_url

    @property
    def model(self) -> str:
        return self.primary.model

    async def decide(
        self, questions: list[Question], *, text: str = "", images: tuple = (), state: dict | None = None
    ) -> list[Answer]:
        try:
            return await self.primary.decide(questions, text=text, images=images, state=state)
        except httpx.TransportError as exc:
            # Never silent: the downgrade is visible in the brain log with
            # the failure class (never the URL or reply body).
            logging.getLogger("freefall.decider").warning(
                "http decider %s unreachable (%s); answering with local heuristics this call",
                self.name,
                type(exc).__name__,
            )
            return await self.fallback.decide(questions, text=text, images=images, state=state)


def create(model: str | None, config) -> _FallbackDecider:
    from .local import LocalDecider

    primary = HttpDecider(model or MODEL, base_url=config.base_url("http") or "http://127.0.0.1:8199/v1")
    return _FallbackDecider(primary, LocalDecider())
