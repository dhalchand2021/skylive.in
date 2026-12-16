"""Strands Decider on your own `strands-decider serve` (`strands[:<model>]`).

Runs a Strands Decider v2 model from Hugging Face on this computer, no key:

    pip install "strands-decider[mps]"   # [cuda] or [cpu] on other machines
    strands-decider serve StrandsAgents/strands-decider-E2B-gemma4-v2-2611 --port 8000

The same System One request as Jev and Nemotron (POST /v1/systemone). v2 models
read images, so frames go in `images`, and a question with only a screenshot
(Live mode's `check` tool, the MCP `decide` op) works with this backend.

A reply that is not a complete, well-formed answer set raises
MalformedDecision, and the safety gate asks. A server that cannot be reached or
times out is a failed decider, like any other backend. Errors never echo the
reply body or the URL.
"""

import base64
from time import perf_counter

from ..providers._http import client
from .base import MalformedDecision
from .jev import systemone_answers, systemone_questions
from .structured import validate

MODEL = "StrandsAgents/strands-decider-E2B-gemma4-v2-2611"
BASE_URL = "http://127.0.0.1:8000/v1"


class StrandsDecider:
    # ponytail: the gate keeps its offline risk check as a floor (like Nemotron)
    # until risk on screenshots is measured; drop this flag after that.
    text_only = True

    def __init__(self, model=MODEL, *, base_url=BASE_URL):
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.name = f"strands:{model}"

    async def decide(self, questions, *, text="", images=(), state=None):
        if not questions:
            return []
        validate(questions)
        start = perf_counter()
        body = {
            "model": self.model,
            "state": {"text": text, "context": state or {}},
            "questions": systemone_questions(questions),
            "images": [base64.b64encode(f.jpeg).decode("ascii") for f in images],
        }
        response = await client(self.base_url).post(f"{self.base_url}/systemone", json=body, timeout=30)
        if response.status_code >= 400:
            raise MalformedDecision(f"Strands Decider server answered HTTP {response.status_code}")
        try:
            return systemone_answers(questions, response.json(), self.name, start)
        except (ValueError, RecursionError):
            raise MalformedDecision("Strands Decider server sent no usable answers") from None


def create(model, config):
    return StrandsDecider(model or MODEL, base_url=config.base_url("strands") or BASE_URL)
