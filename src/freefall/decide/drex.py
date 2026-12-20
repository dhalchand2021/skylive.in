"""Nace Drex on the Nace console (`drex[:<model>]`), POST /v1/systemone.

The same System One questions and answers as Jev (decide/jev.py), sent to
https://console.nace.ai/v1 with a Nace key (NACE_API_KEY, or DREX_API_KEY).
`drex-latest` by default. Frames go as TypeSafe's `assets`, which Drex reads
(https://console.nace.ai/docs). Every request names Freefall in
`X-Nace-Client`, so Nace can count Freefall's traffic; nothing else about the
user or the task is added.

`drex:openrouter:<model>` sends the same request to OpenRouter's Decisions
API instead (e.g. `drex:openrouter:nace-ai/drex-max-v2`), on the OpenRouter
key the planner already uses.

A reply that is not a complete, well-formed answer set (a 4xx status, no
JSON, a missing question, a wrong type, a value out of range) raises
MalformedDecision, so the safety gate asks instead of falling back to the
offline check. A busy, rate-limited or unreachable backend is a failed
decider, like any other. Errors never echo the reply body, the URL or the key.
"""

import base64
import os
from time import perf_counter
from uuid import uuid4

import httpx

from .. import __version__
from ..providers._http import client
from .base import MalformedDecision
from .jev import JevDecider, systemone_answers, systemone_questions
from .structured import validate

MODEL = "drex-latest"
BASE_URL = "https://console.nace.ai/v1"
CLIENT = f"freefall/{__version__}"


class DrexDecider:
    def __init__(self, model=MODEL, *, api_key=None, base_url=BASE_URL):
        self.model = model
        self.api_key = api_key
        self.base_url = (base_url or BASE_URL).rstrip("/")
        self.name = f"drex:{model}"

    async def decide(self, questions, *, text="", images=(), state=None):
        if not questions:
            return []
        validate(questions)
        key = self.api_key or os.environ.get("NACE_API_KEY") or os.environ.get("DREX_API_KEY")
        if not key:
            raise RuntimeError("no Nace API key (set NACE_API_KEY)")
        start = perf_counter()
        evidence = {"text": text, "context": state or {}}
        body = {"model": self.model, "state": evidence, "questions": systemone_questions(questions)}
        if images:
            # TypeSafe's `assets` form, as decide/jev.py sends it, which Drex reads too.
            assets = {
                str(uuid4()): {
                    "type": "image",
                    "format": "jpg",
                    "data_base64": base64.b64encode(f.jpeg).decode("ascii"),
                }
                for f in images
            }
            evidence["frames"] = list(assets)
            body["assets"] = assets
        response = await client(self.base_url).post(
            f"{self.base_url}/systemone",
            json=body,
            headers={"Authorization": f"Bearer {key}", "X-Nace-Client": CLIENT, "User-Agent": CLIENT},
            timeout=httpx.Timeout(30.0, connect=10.0),
        )
        if response.status_code in (408, 429) or response.status_code >= 500:
            # Busy, rate limited or down: a failed decider, not an answer.
            raise RuntimeError(f"Drex answered HTTP {response.status_code}")
        if response.status_code >= 400:
            raise MalformedDecision(f"Drex answered HTTP {response.status_code}")
        try:
            return systemone_answers(questions, response.json(), self.name, start)
        except (ValueError, TypeError, RecursionError):
            raise MalformedDecision("Drex sent no usable answers") from None


def create(model, config):
    if model and model.startswith("openrouter:"):
        # drex:openrouter:nace-ai/drex-max-v2 -> OpenRouter Decisions API, as for Jev
        return JevDecider(
            model.split(":", 1)[1],
            api_key=config.api_key("openrouter"),
            base_url=config.base_url("openrouter") or "https://openrouter.ai/api/v1",
            openrouter=True,
        )
    return DrexDecider(model or MODEL, api_key=config.api_key("nace"), base_url=config.base_url("nace") or BASE_URL)
