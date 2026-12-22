"""Sing VL S1's own local server. It takes System One questions like Jev,
but reads an ordered list of images directly, without asset references.
"""

import base64
import ipaddress
from time import perf_counter

import httpx

from ..config import Config, ConfigError
from ..providers._http import client
from .base import MalformedDecision
from .jev import systemone_answers, systemone_questions
from .structured import validate


def server_url(config: Config) -> str:
    """Keep screen frames on loopback, even if a remote HTTPS URL was configured."""
    raw = config.base_url_unchecked("singvl") or "http://127.0.0.1:8173/v1"
    try:
        url = httpx.URL(raw)
        if (
            url.scheme in ("http", "https")
            and ipaddress.ip_address(url.host).is_loopback
            and (url.port is None or 1 <= url.port <= 65535)
            and not url.userinfo
            and "#" not in raw
            and url.raw_path == b"/v1"
        ):
            return str(url)
    except (ValueError, httpx.InvalidURL):
        pass
    raise ConfigError("SingVL needs a loopback URL like http://127.0.0.1:8173/v1 without credentials or a query")


class SingVLDecider:
    name = "singvl"

    def __init__(self, config: Config):
        self.base_url = server_url(config)

    async def decide(self, questions, *, text="", images=(), state=None):
        if not questions:
            return []
        validate(questions)
        if len(images) > 4:
            raise ValueError("SingVL accepts at most four frames per request")
        start = perf_counter()
        body = {
            "state": {"text": text, "context": state or {}} if text or state else {},
            "questions": systemone_questions(questions),
        }
        if images:
            body["images"] = [
                "data:image/jpeg;base64," + base64.b64encode(frame.jpeg).decode("ascii") for frame in images
            ]
        response = await client(self.base_url).post(
            f"{self.base_url}/systemone", json=body, timeout=10, follow_redirects=False
        )
        if not response.is_success:
            raise MalformedDecision(f"SingVL server answered HTTP {response.status_code}")
        try:
            reply = response.json()
            # The shared decoder can infer a missing type. Require the native
            # server's explicit type before accepting a safety score.
            for name, question in body["questions"].items():
                if reply["answers"][name]["type"] != question["type"]:
                    raise ValueError("Wrong decision type")
            return systemone_answers(questions, reply, self.name, start)
        except (KeyError, TypeError, ValueError, RecursionError):
            raise MalformedDecision("SingVL server sent no usable answers") from None


def create(model, config):
    if model:
        raise ConfigError("Use --decider singvl and choose the checkpoint when starting the SingVL server")
    return SingVLDecider(config)
