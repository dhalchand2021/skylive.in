"""NVIDIA Nemotron 3.5 Decision on your own vLLM or SGLang server (`nemotron[:<model>]`),
or on NVIDIA's hosted API catalog (`nemotron:nvidia/nemotron-3.5-decision-8b` with
FREEFALL_NEMOTRON_BASE_URL=https://integrate.api.nvidia.com/v1).

The same System One request as Jev (POST /systemone). No key is required, and
none is sent unless NVIDIA_API_KEY (or [keys] nemotron) is set; NVIDIA's API
catalog rejects the request without it, a local server ignores it. The model
reads text only, so frames are never sent: a screenshot question is judged from
the text that comes with it (task, plan, accessibility state). A question with
nothing but a screenshot fails, so Live mode's `check` tool and the MCP
`decide` op do not work with this backend. `text_only` makes the safety gate
keep its offline check as a floor: this model cannot see what a pixel click
lands on.

A reply that is not a complete, well-formed answer set (an error status, no
JSON, empty, a missing question, a wrong type, a value out of range) raises
MalformedDecision, and the safety gate asks: it never reads such a reply as
"no risk" and never drops to the offline check for it. A server that cannot
be reached or times out is a failed decider, like any other backend. Errors
never echo the reply body or the URL.
"""

from time import perf_counter

from ..providers._http import client
from .base import MalformedDecision
from .jev import systemone_answers, systemone_questions
from .structured import validate

MODEL = "nvidia/NVIDIA-Nemotron-3.5-Decision-8B-NVFP4"
NIM_BASE_URL = "https://integrate.api.nvidia.com/v1"
NIM_MODEL = "nvidia/nemotron-3.5-decision-8b"
LOCAL_BASE_URL = "http://127.0.0.1:8000/v1"


class NemotronDecider:
    text_only = True

    def __init__(self, model=MODEL, *, base_url="", api_key=None):
        self.model = model
        self.base_url = (base_url or (NIM_BASE_URL if api_key else LOCAL_BASE_URL)).rstrip("/")
        self.api_key = api_key
        self.name = f"nemotron:{model}"

    async def decide(self, questions, *, text="", images=(), state=None):
        if not questions:
            return []
        validate(questions)
        if images and not text and not state:
            raise ValueError("Nemotron Decision reads text only and got only a screenshot")
        start = perf_counter()
        body = {
            "model": self.model,
            "state": {"text": text, "context": state or {}},
            "questions": systemone_questions(questions),
        }
        headers = {"authorization": f"Bearer {self.api_key}"} if self.api_key else None
        response = await client(self.base_url).post(
            f"{self.base_url}/systemone", json=body, headers=headers, timeout=10
        )
        if response.status_code >= 400:
            raise MalformedDecision(f"Nemotron server answered HTTP {response.status_code}")
        try:
            return systemone_answers(questions, response.json(), self.name, start)
        except (ValueError, RecursionError):
            # JSONDecodeError is a ValueError; so is every shape check.
            raise MalformedDecision("Nemotron server sent no usable answers") from None


def create(model, config):
    api_key = config.api_key("nemotron")
    base_url = (config.base_url("nemotron") or (NIM_BASE_URL if api_key else LOCAL_BASE_URL)).rstrip("/")
    return NemotronDecider(
        model or (NIM_MODEL if base_url == NIM_BASE_URL else MODEL),
        base_url=base_url,
        api_key=api_key,
    )
