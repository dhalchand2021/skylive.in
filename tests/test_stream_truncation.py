"""Token-limited replies never finish a partial command (#1483)."""

import asyncio
import json

import httpx
import pytest

from freefall import cli, providers
from freefall.config import Config
from freefall.providers import _http
from freefall.providers.anthropic import AnthropicProvider
from freefall.providers.gemini import GeminiProvider
from freefall.providers.openai_compatible import OpenAICompatibleProvider
from test_brain import make


def provider(vendor):
    url = "https://fixture.invalid/v1"
    if vendor == "anthropic":
        return AnthropicProvider("fixture", "fixture", url)
    if vendor == "gemini":
        return GeminiProvider("fixture", "fixture", url, thinking=None)
    return OpenAICompatibleProvider("fixture", None, url)


def response(vendor, text, truncated):
    if vendor == "anthropic":
        events = [
            {"type": "content_block_delta", "delta": {"type": "text_delta", "text": text}},
            {
                "type": "message_delta",
                "delta": {"stop_reason": "max_tokens" if truncated else "end_turn"},
                "usage": {"output_tokens": 20},
            },
            {"type": "message_stop"},
        ]
    elif vendor == "gemini":
        events = [
            {"candidates": [{"content": {"parts": [{"text": text}]}}]},
            {"candidates": [{"finishReason": "MAX_TOKENS" if truncated else "STOP"}]},
            {"usageMetadata": {"candidatesTokenCount": 20}},
        ]
    else:
        events = [
            {"choices": [{"delta": {"content": text}}]},
            {"choices": [{"delta": {}, "finish_reason": "length" if truncated else "stop"}]},
            {"choices": [], "usage": {"completion_tokens": 20}},
        ]
    body = "".join(f"data: {json.dumps(event)}\n\n" for event in events) + "data: [DONE]\n\n"
    return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})


def run_plan(monkeypatch, vendor, replies):
    brain, _, backend, _ = make("", max_turns=len(replies), verify_done=False)
    brain.provider = provider(vendor)
    requests, logs = [], []
    monkeypatch.setattr(brain, "_log", lambda kind, **fields: logs.append((kind, fields)))

    def reply(request):
        index = len(requests)
        requests.append(json.loads(request.content))
        text, truncated = replies[index]
        return response(vendor, text, truncated)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            monkeypatch.setattr(_http, "client", lambda base_url: client)
            return await brain.run("read the label")

    result = asyncio.run(run())
    assert brain.cfg.dry_run
    assert result.status != "error"
    assert len(requests) == len(replies)
    return brain, result, backend, requests, logs


@pytest.mark.parametrize("vendor", ["anthropic", "openai-compatible", "gemini"])
@pytest.mark.parametrize(
    "tail", ["click 640 3", "scroll 400 300 0 -5", "type hello wor", 'type "hello wor', 'done "partial"']
)
def test_token_limit_drops_the_partial_line_but_keeps_finished_lines(monkeypatch, vendor, tail):
    brain, result, backend, _, logs = run_plan(monkeypatch, vendor, [(f"click 10 10\n{tail}", True)])
    assert [t.command for t in result.timings] == ["click 10 10"]
    assert [e.kind for e in backend.posted].count("mouse_down") == 1
    assert brain.provider.timing.truncated
    assert any("token limit" in feedback for feedback in brain.feedback)
    assert [fields["raw"] for kind, fields in logs if kind == "reply_cut"] == [tail]
    assert not any(kind == "rejected" for kind, _ in logs)


@pytest.mark.parametrize("vendor", ["anthropic", "openai-compatible", "gemini"])
@pytest.mark.parametrize("tail", ["click 640 3", "scroll 400 300 0 -5", "type hello wor", 'done "ready"'])
def test_normal_stop_still_flushes_an_unterminated_command(monkeypatch, vendor, tail):
    brain, result, _, _, logs = run_plan(monkeypatch, vendor, [(f"click 10 10\n{tail}", False)])
    assert [t.command for t in result.timings] == ["click 10 10", tail]
    assert not brain.provider.timing.truncated
    assert not any(kind == "reply_cut" for kind, _ in logs)


@pytest.mark.parametrize("vendor", ["anthropic", "openai-compatible", "gemini"])
def test_token_limit_does_not_drop_a_newline_terminated_last_command(monkeypatch, vendor):
    _, result, _, _, _ = run_plan(monkeypatch, vendor, [("click 10 10\nclick 20 20\n", True)])
    assert [t.command for t in result.timings] == ["click 10 10", "click 20 20"]


@pytest.mark.parametrize("vendor", ["anthropic", "openai-compatible", "gemini"])
def test_token_limit_with_only_an_unfinished_command_posts_nothing(monkeypatch, vendor):
    brain, result, backend, _, _ = run_plan(monkeypatch, vendor, [("click 640 3", True)])
    assert result.commands == 0 and result.timings == []
    assert backend.posted == []
    assert any("token limit" in feedback for feedback in brain.feedback)


@pytest.mark.parametrize("vendor", ["anthropic", "openai-compatible", "gemini"])
def test_next_turn_receives_cutoff_feedback_and_resets_timing(monkeypatch, vendor):
    brain, result, _, requests, _ = run_plan(
        monkeypatch, vendor, [("click 10 10\nclick 640 3", True), ('done "ready"', False)]
    )
    assert [t.command for t in result.timings] == ["click 10 10", 'done "ready"']
    assert result.status == "done"
    assert "token limit" in json.dumps(requests[1])
    assert not brain.provider.timing.truncated


@pytest.mark.parametrize("vendor", ["anthropic", "openai-compatible", "gemini"])
def test_doctor_ping_can_succeed_at_its_small_token_limit(monkeypatch, vendor):
    p = provider(vendor)
    monkeypatch.setattr(providers, "get_provider", lambda spec, cfg: p)

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda request: response(vendor, "ok", True))
        ) as client:
            monkeypatch.setattr(_http, "client", lambda base_url: client)
            return await cli._ping(f"{vendor}:fixture", Config())

    ok, detail = asyncio.run(run())
    assert ok and "reply 'ok'" in detail
    assert p.timing.truncated
