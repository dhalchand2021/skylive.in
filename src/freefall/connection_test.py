"""One explicit Models > Test Connection request, isolated from the active session."""

from __future__ import annotations

import asyncio
import json
import ssl
import time

import httpx

from .audio.stt import pcm_to_wav
from .config import Config
from .providers._http import aclose_all, client
from .providers.openai_compatible import build_payload
from .types import Message


async def _check(service: str, model: str) -> str:
    # Use only the selected settings passed by the app. Never load a project
    # config or substitute a different provider when a key is missing.
    cfg = Config(base_urls={})
    vendor = {"llm": "openai-compatible", "stt": "remote-stt"}[service]
    url = cfg.base_url(vendor)
    if not url:
        return "invalid"
    key = cfg.api_key(vendor)
    headers = {"authorization": f"Bearer {key}"} if key else {}
    if service == "stt":
        response = await client(url).post(
            f"{url}/audio/transcriptions",
            headers=headers,
            data={"model": model, "response_format": "json"},
            files={"file": ("test.wav", pcm_to_wav(bytes(48000), 24000), "audio/wav")},
        )
        response.raise_for_status()
        data = response.json()
        # Silence normally transcribes as an empty string.
        valid = isinstance(data, dict) and isinstance(data.get("text"), str) and not data.get("error")
        return "ok" if valid else "invalid"

    payload = build_payload(model, [Message("user", "1+1")], (), max_tokens=8)
    async with client(url).stream("POST", f"{url}/chat/completions", headers=headers, json=payload) as response:
        response.raise_for_status()
        async for line in response.aiter_lines():
            if not line.startswith("data:"):
                continue
            raw = line[5:].strip()
            if raw == "[DONE]":
                break
            if not raw:
                continue
            chunk = json.loads(raw)
            if not isinstance(chunk, dict) or chunk.get("error"):
                return "invalid"
            for choice in chunk.get("choices") or []:
                delta = choice.get("delta") if isinstance(choice, dict) else None
                if not isinstance(delta, dict):
                    continue
                # A stream can begin with a role-only event and then fail.
                for field in ("content", "reasoning_content", "reasoning"):
                    token = delta.get(field)
                    if isinstance(token, str) and token:
                        return "ok"
    return "invalid"


async def probe(service: str, model: str) -> str:
    """Emit only fixed status codes and elapsed time. Never echo a remote body or an exception."""
    start = time.monotonic()
    try:
        async with asyncio.timeout(30):
            status = await _check(service, model)
        if status == "ok":
            return f"ok {round((time.monotonic() - start) * 1000)}"
        return status
    except httpx.HTTPStatusError as exc:
        return f"http {exc.response.status_code}"
    except (TimeoutError, httpx.TimeoutException):
        return "timeout"
    except httpx.ConnectError as exc:
        cause = exc.__cause__
        while cause is not None:
            if isinstance(cause, ssl.SSLError):
                return "tls"
            cause = cause.__cause__
        return "connect"
    except httpx.HTTPError:
        return "connect"
    except (ValueError, TypeError):
        return "invalid"
    finally:
        await aclose_all()
