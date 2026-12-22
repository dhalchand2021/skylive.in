"""A reply cut at the output token limit never runs its half-written last
line (public #1483): `click 640 300` cut to `click 640 3` is a valid command
the model never meant. The finished lines before the cut still run."""

import asyncio
import json

import httpx
import pytest

from freefall.providers import get_provider
from freefall.providers.base import ProviderError
from freefall.providers.fake import FakeProvider
from test_brain import _clicks, _live
import test_providers
from test_providers import cfg_with, collect, sse

mock = test_providers.mock  # the fixture that answers HTTP requests in memory


class CutProvider(FakeProvider):
    """Streams the first script and reports, like a real adapter, that the
    reply stopped at the token limit."""

    async def stream(self, messages, **kw):
        async for piece in super().stream(messages, **kw):
            yield piece
        if len(self.calls) == 1:
            self.timing.truncated = True


def _run(script, *, cut=True):
    brain, _, backend, _ = _live(script, max_turns=2)
    brain.provider = (CutProvider if cut else FakeProvider)(script=[script, 'done "ok"\n'])
    logged = []
    log = brain._log
    brain._log = lambda kind, **kw: (logged.append((kind, kw)), log(kind, **kw))
    asyncio.run(brain.run("click the button"))
    return brain, backend, logged


def test_the_finished_line_runs_and_the_cut_line_does_not():
    brain, backend, logged = _run("click 640 300\nclick 640 3")
    assert _clicks(backend) == 1
    assert ("reply_cut", {"turn": 1, "raw": "click 640 3"}) in logged
    told = brain.provider.calls[1]["messages"][1].content
    assert "cut off at the token limit" in told and "'click 640 3' did not run" in told
    assert "no valid command lines" not in told


def test_a_reply_cut_before_any_newline_runs_nothing():
    brain, backend, _ = _run("click 640 3")
    assert _clicks(backend) == 0
    told = brain.provider.calls[1]["messages"][1].content
    assert "cut off at the token limit" in told and "no valid command lines" not in told


def test_a_finished_reply_still_runs_its_unterminated_last_line():
    _, backend, logged = _run("click 640 300\nclick 640 3", cut=False)
    assert _clicks(backend) == 2
    assert not any(kind == "reply_cut" for kind, _ in logged)


# ------------------------------------------------- each adapter reports the cut


@pytest.mark.parametrize(
    "spec, env, events",
    [
        (
            "anthropic:claude-haiku-5-5",
            {"ANTHROPIC_API_KEY": "k"},
            [
                {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "click 1 2\nclick 6"}},
                {"type": "message_delta", "delta": {"stop_reason": "{stop}"}, "usage": {"output_tokens": 9}},
                {"type": "message_stop"},
            ],
        ),
        (
            "openrouter:some/model",
            {"OPENROUTER_API_KEY": "k"},
            [
                {"choices": [{"delta": {"content": "click 1 2\nclick 6"}}]},
                {"choices": [{"delta": {}, "finish_reason": "{stop}"}]},
            ],
        ),
        (
            "gemini:gemini-3.1-flash-lite",
            {"GEMINI_API_KEY": "g"},
            [
                {"candidates": [{"content": {"parts": [{"text": "click 1 2\nclick 6"}]}}]},
                {"candidates": [{"content": {"parts": []}, "finishReason": "{stop}"}]},
            ],
        ),
    ],
)
@pytest.mark.parametrize("at_limit", [True, False])
def test_adapters_say_when_the_reply_stopped_at_the_limit(mock, monkeypatch, spec, env, events, at_limit):
    limit = {"anthropic": "max_tokens", "openrouter": "length", "gemini": "MAX_TOKENS"}[spec.split(":")[0]]
    normal = {"anthropic": "end_turn", "openrouter": "stop", "gemini": "STOP"}[spec.split(":")[0]]
    stop = limit if at_limit else normal
    filled = [_fill(e, stop) for e in events]
    mock(lambda r: sse(filled))
    p = get_provider(spec, cfg_with(monkeypatch, **env))
    assert "".join(collect(p)) == "click 1 2\nclick 6"
    assert p.timing.truncated is at_limit


def _fill(value, stop):
    if isinstance(value, dict):
        return {k: _fill(v, stop) for k, v in value.items()}
    if isinstance(value, list):
        return [_fill(v, stop) for v in value]
    return stop if value == "{stop}" else value


def _mock_responses(monkeypatch, handler):
    real_client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: real_client(transport=httpx.MockTransport(handler)))


@pytest.mark.parametrize("at_limit", [True, False])
def test_openai_responses_marks_max_output_tokens_as_truncated(monkeypatch, at_limit):
    end = (
        {
            "type": "response.incomplete",
            "response": {
                "incomplete_details": {"reason": "max_output_tokens"},
                "usage": {"input_tokens": 12, "output_tokens": 50},
            },
        }
        if at_limit
        else {
            "type": "response.completed",
            "response": {"usage": {"input_tokens": 12, "output_tokens": 50}},
        }
    )
    _mock_responses(
        monkeypatch,
        lambda r: sse([{"type": "response.output_text.delta", "delta": "click 1 2\nclick 6"}, end]),
    )
    p = get_provider("openai:gpt-6-luna", cfg_with(monkeypatch, OPENAI_API_KEY="k"))
    assert "".join(collect(p)) == "click 1 2\nclick 6"
    assert p.timing.truncated is at_limit
    assert p.timing.done_at is not None
    assert (p.timing.input_tokens, p.timing.output_tokens) == (12, 50)


@pytest.mark.parametrize(
    "response_obj",
    [
        {"incomplete_details": {"reason": "max_output_tokens"}},
        {"incomplete_details": {"reason": "max_output_tokens"}, "usage": None},
        {"incomplete_details": {"reason": "max_output_tokens"}, "usage": "bad"},
    ],
)
def test_openai_responses_max_output_tokens_without_usage(monkeypatch, response_obj):
    _mock_responses(
        monkeypatch,
        lambda r: sse(
            [
                {"type": "response.output_text.delta", "delta": "click 1 2\n"},
                {"type": "response.incomplete", "response": response_obj},
            ]
        ),
    )
    p = get_provider("openai:gpt-6-luna", cfg_with(monkeypatch, OPENAI_API_KEY="k"))
    assert "".join(collect(p)) == "click 1 2\n"
    assert p.timing.truncated is True
    assert p.timing.done_at is not None
    assert (p.timing.input_tokens, p.timing.output_tokens) == (None, None)


@pytest.mark.parametrize(
    "end_event, match",
    [
        (
            {"type": "response.incomplete", "response": {"incomplete_details": {"reason": "content_filter"}}},
            "content_filter",
        ),
        (
            {"type": "response.incomplete", "response": {"incomplete_details": {"reason": "other"}}},
            "response.incomplete",
        ),
        ({"type": "response.incomplete", "response": {"incomplete_details": None}}, "response.incomplete"),
        (
            {"type": "response.incomplete", "response": {"incomplete_details": "max_output_tokens"}},
            "response.incomplete",
        ),
        ({"type": "response.incomplete", "response": {}}, "response.incomplete"),
        ({"type": "response.incomplete", "response": None}, "response.incomplete"),
        ({"type": "response.incomplete", "response": "bad"}, "response.incomplete"),
        ({"type": "response.incomplete"}, "response.incomplete"),
    ],
)
def test_openai_responses_incomplete_for_other_reasons_still_raises(monkeypatch, end_event, match):
    _mock_responses(
        monkeypatch,
        lambda r: sse([{"type": "response.output_text.delta", "delta": "click 1 2\n"}, end_event]),
    )
    p = get_provider("openai:gpt-6-luna", cfg_with(monkeypatch, OPENAI_API_KEY="k"))
    with pytest.raises(ProviderError, match=match):
        collect(p)
    assert p.timing.truncated is False


def test_openai_responses_cut_reply_runs_finished_lines_in_brain_turn(monkeypatch):
    seen = []
    replies = [
        [
            {"type": "response.output_text.delta", "delta": "click 640 300\nclick 640 3"},
            {
                "type": "response.incomplete",
                "response": {
                    "incomplete_details": {"reason": "max_output_tokens"},
                    "usage": {"input_tokens": 20, "output_tokens": 800},
                },
            },
        ],
        [
            {"type": "response.output_text.delta", "delta": 'done "ok"\n'},
            {"type": "response.completed", "response": {"usage": {"input_tokens": 30, "output_tokens": 5}}},
        ],
    ]

    def handle(request):
        idx = len(seen)
        seen.append(json.loads(request.content))
        return sse(replies[idx])

    _mock_responses(monkeypatch, handle)
    brain, _, backend, _ = _live("click 640 300\n", max_turns=2)
    brain.provider = get_provider("openai:gpt-6-luna", cfg_with(monkeypatch, OPENAI_API_KEY="k"))
    logged = []
    log = brain._log
    brain._log = lambda kind, **kw: (logged.append((kind, kw)), log(kind, **kw))
    asyncio.run(brain.run("click the button"))
    assert len(seen) == 2
    assert _clicks(backend) == 1
    assert ("reply_cut", {"turn": 1, "raw": "click 640 3"}) in logged
    turn2_text = str(seen[1]["input"])
    assert "cut off at the token limit" in turn2_text and "'click 640 3' did not run" in turn2_text
