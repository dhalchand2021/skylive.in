"""Stream text commands from the OpenAI Responses SSE endpoint."""

import base64
import json
import os
import sys
from dataclasses import asdict

import httpx

from ._http import _safe_error_text
from .base import EmptyResponsesText, Frame, Message, ProviderError, StreamTiming, parse_retry_after


def _completed_text(obj):
    """Only recover a complete assistant message, never reasoning or tool arguments."""
    if obj.get("status", "completed") != "completed" or obj.get("error") or obj.get("incomplete_details"):
        raise ProviderError("OpenAI Responses: unsuccessful completion")
    candidates = []
    for item in obj.get("output") or []:
        if item.get("type") == "reasoning":
            continue
        if item.get("type") != "message" or item.get("role", "assistant") != "assistant":
            raise ProviderError("OpenAI Responses: unsupported output item")
        parts = item.get("content") or []
        if any(p.get("type") != "output_text" for p in parts):
            raise ProviderError("OpenAI Responses: refused or unsupported content")
        text = "\n".join(p["text"] for p in parts)
        # rdcore can emit many empty assistant messages between reasoning items.
        if not text.strip():
            continue
        if item.get("status", "completed") != "completed":
            raise ProviderError("OpenAI Responses: incomplete final message")
        candidates.append(text)
    if len(candidates) > 1:
        # Do not concatenate or replay alternative command plans.
        raise EmptyResponsesText("OpenAI Responses: multiple nonempty plans, none executed")
    return candidates[0] if candidates else ""


_PLAN_FORMAT = {
    "type": "json_schema",
    "name": "plan",
    "strict": True,
    "schema": {
        "type": "object",
        "properties": {"commands": {"type": "string"}},
        "required": ["commands"],
        "additionalProperties": False,
    },
}


def _plan_text(payload):
    try:
        plan = json.loads(payload)
    except ValueError:
        raise EmptyResponsesText("Invalid structured plan, nothing executed") from None
    if (
        not isinstance(plan, dict)
        or set(plan) != {"commands"}
        or not isinstance(plan["commands"], str)
        or not plan["commands"].strip()
    ):
        raise EmptyResponsesText("No valid commands in structured plan")
    return plan["commands"]


def image_part(frame: Frame):
    data = base64.b64encode(frame.jpeg).decode("ascii")
    return {"type": "input_image", "image_url": "data:image/jpeg;base64," + data}


def inputs(messages, images):
    items = [{"role": m.role, "content": m.content} for m in messages]
    if images:
        if not items or items[-1]["role"] != "user":
            items.append({"role": "user", "content": ""})
        text = items[-1]["content"]
        parts = [{"type": "input_text", "text": text}] if text else []
        items[-1]["content"] = parts + [image_part(f) for f in images]
    return items


class OpenAIResponses:
    supports_images = True
    supports_audio_in = False

    def __init__(self, model="gpt-6-luna", *, api_key=None, base_url="https://api.openai.com/v1"):
        self.model = model
        self.name = f"openai:{model}"
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")

    async def stream(self, messages: list[Message], *, images=(), tools=(), max_tokens=800):
        self.timing = StreamTiming()
        body = {
            "model": self.model,
            "input": inputs(messages, images),
            "stream": True,
            "store": False,
            "max_output_tokens": max_tokens,
        }
        if tools:
            body["tools"] = [{"type": "function", **asdict(t)} for t in tools]
        # Only this gateway's text-command planner needs a structured envelope.
        # Keep other models, tool calls and non-planner requests unchanged.
        structured = (
            self.base_url == "https://api.rdcore.asia/v1"
            and self.model == "gpt-6-luna"
            and not tools
            and bool(messages)
            and messages[0].role == "system"
            and messages[0].content.startswith("You are Freefall, an agent that operates")
        )
        buffered = []
        if structured:
            body["text"] = {"format": _PLAN_FORMAT}
            body["input"][0]["content"] += (
                "\nTransport: put the plain text command lines in one JSON string named commands, "
                "separated by newlines. Do not call tools."
            )
        key = self.api_key or os.environ.get("OPENAI_API_KEY")
        if not key:
            raise ProviderError("no OpenAI API key (set OPENAI_API_KEY)")
        async with httpx.AsyncClient(timeout=60) as client:
            async with client.stream(
                "POST",
                f"{self.base_url}/responses",
                headers={"Authorization": f"Bearer {key}"},
                json=body,
            ) as response:
                self.timing.mark_headers()
                host = httpx.URL(self.base_url).host
                if not response.is_success:
                    # The body says why (invalid_api_key, model_not_found,
                    # rate_limit_exceeded); keys are scrubbed from it.
                    reason = _safe_error_text(await response.aread(), limit=200)
                    raise ProviderError(
                        f"HTTP {response.status_code} from {host}" + (f": {reason}" if reason else ""),
                        status=response.status_code,
                        retry_after=parse_retry_after(response.headers.get("retry-after")),
                    )
                saw_event = False
                has_text = False
                deltas = 0
                fallback = ""
                obj = {}
                as_json = response.headers.get("content-type", "").split(";")[0].strip() == "application/json"
                if as_json:
                    await response.aread()
                    obj = response.json()
                    if not isinstance(obj, dict) or obj.get("status") != "completed":
                        raise ProviderError("OpenAI Responses: expected completed JSON response")
                    fallback = _completed_text(obj)
                else:
                    async for line in response.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            break
                        try:
                            event = json.loads(data)
                        except json.JSONDecodeError:
                            raise ProviderError(f"{host} sent a reply that is not valid JSON") from None
                        saw_event = True
                        kind = event.get("type") if isinstance(event, dict) else None
                        if kind == "response.output_text.delta":
                            deltas += 1
                            has_text |= bool(event["delta"].strip())
                            self.timing.mark_token()
                            if structured:
                                buffered.append(event["delta"])
                            else:
                                yield event["delta"]
                        elif kind == "response.output_text.done" and not has_text:
                            text = event.get("text") or ""
                            if text.strip():
                                if fallback.strip():
                                    raise EmptyResponsesText("OpenAI Responses: multiple final text parts")
                                fallback = text
                        elif kind == "response.completed":
                            obj = event["response"]
                            if structured or not has_text:
                                fallback = _completed_text(obj) or fallback
                            break
                        elif kind in (
                            "error",
                            "response.failed",
                            "response.incomplete",
                            "response.refusal.done",
                        ):
                            details = (event.get("response") or {}).get("incomplete_details") or {}
                            hit_limit = details.get("reason") == "max_output_tokens"
                            print(
                                f"Responses: event={kind} deltas={deltas} max={max_tokens} hit_limit={hit_limit}",
                                file=sys.stderr,
                                flush=True,
                            )
                            if hit_limit:
                                raise ProviderError(f"OpenAI Responses: reached max_output_tokens={max_tokens}")
                            raise ProviderError(f"OpenAI Responses: {kind}" + _event_reason(event))
                    else:
                        if not saw_event:
                            kind = response.headers.get("content-type", "").split(";")[0] or "no content type"
                            raise ProviderError(f"{host} sent no stream events (reply type {kind})")
                        raise ProviderError("Responses stream ended prematurely")
                usage = obj.get("usage") or {}
                self.timing.input_tokens = usage.get("input_tokens")
                self.timing.output_tokens = usage.get("output_tokens")
                source = "delta" if has_text else ("final" if fallback.strip() else "empty")
                items = obj.get("output") or []
                messages = [i for i in items if i.get("type") == "message"]
                blank = sum(not any((p.get("text") or "").strip() for p in m.get("content") or []) for m in messages)
                tokens = self.timing.output_tokens
                print(
                    f"Responses: structured={structured} source={source} messages={len(messages)} blank={blank} deltas={deltas} max={max_tokens} "
                    f"output_tokens={tokens if isinstance(tokens, int) else 'unknown'}",
                    file=sys.stderr,
                    flush=True,
                )
                if structured:
                    raw = "".join(buffered)
                    if not has_text and not fallback.strip():
                        raise EmptyResponsesText("the planner returned no text")
                    commands = _plan_text(fallback if fallback.strip() else raw)
                    if has_text and fallback.strip() and _plan_text(raw) != commands:
                        raise EmptyResponsesText("Inconsistent structured plan, nothing executed")
                    self.timing.mark_token()
                    yield commands
                elif not has_text:
                    if not fallback.strip():
                        raise EmptyResponsesText("the planner returned no text")
                    self.timing.mark_token()
                    yield fallback
                self.timing.mark_done()


def _event_reason(event: dict) -> str:
    """ ": <code>: <message>" of an error event, scrubbed, or ""."""
    err = event.get("error")
    if not isinstance(err, dict):
        response = event.get("response")
        err = response.get("error") or response.get("incomplete_details") if isinstance(response, dict) else None
    if not isinstance(err, dict):
        return ""
    text = _safe_error_text(json.dumps({"error": err}).encode(), limit=200)
    return f": {text}" if text else ""


def create(model, config):
    return OpenAIResponses(
        model,
        api_key=config.api_key("openai"),
        base_url=config.base_url("openai") or "https://api.openai.com/v1",
    )
