"""Offline tests for the Anthropic computer use provider (anthropic-computer-use:).

All HTTP traffic is mocked; no network access is used.
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
from contextlib import contextmanager
from unittest.mock import patch

import httpx
import pytest
from PIL import Image

from freefall.cli import _key_vendor
from freefall.commands import Command, coordinate_space, parse_line
from freefall.config import Config
from freefall.providers import _http, get_provider
from freefall.providers.anthropic_computer_use import (
    DEFAULT_MODEL,
    FALLBACK_BETA,
    MAX_LONG_EDGE,
    MAX_VISUAL_TOKENS,
    TOOLSET_NAME,
    TOOLSET_NOTE,
    TOOLSET_TYPE,
    AnthropicComputerUseProvider,
    _Mapper,
    build_payload,
    cursor_from,
    fit_frame,
    fitted_size,
    output_budget,
    screen_index,
    visual_tokens,
)
from freefall.providers.base import Frame, Message, ProviderError

FRAME = Frame(jpeg=b"\xff\xd8\xff\xd9", width=1280, height=800, t=1.0, seq=1)
MSGS = [Message("system", "Write command lines."), Message("user", "Task: search for cats")]
W, H = 1280, 800


@contextmanager
def mock_http(handler):
    """Replace the pooled httpx client in `_http` with a MockTransport client."""
    orig = dict(_http._clients)
    _http._clients.clear()
    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    with patch.object(_http, "client", return_value=mock_client):
        try:
            yield mock_client
        finally:
            asyncio.run(mock_client.aclose())
            _http._clients.clear()
            _http._clients.update(orig)


def sse_response(events):
    body = "".join(f"event: {e.get('type', 'message')}\ndata: {json.dumps(e)}\n\n" for e in events)
    return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})


def run_stream(provider, events, messages=MSGS, images=(FRAME,)):
    seen: list[httpx.Request] = []

    def handle(request):
        seen.append(request)
        return sse_response(events)

    async def go():
        return [c async for c in provider.stream(messages, images=list(images), max_tokens=600)]

    with mock_http(handle):
        chunks = asyncio.run(go())
    return seen, chunks


def tool_use(index, name, partial_json_parts, toolset=TOOLSET_NAME):
    events = [
        {
            "type": "content_block_start",
            "index": index,
            "content_block": {
                "type": "tool_use",
                "id": f"toolu_{index}",
                "name": name,
                "toolset_name": toolset,
                "input": {},
            },
        }
    ]
    events += [
        {"type": "content_block_delta", "index": index, "delta": {"type": "input_json_delta", "partial_json": p}}
        for p in partial_json_parts
    ]
    events.append({"type": "content_block_stop", "index": index})
    return events


def text_block(index, *parts):
    events = [{"type": "content_block_start", "index": index, "content_block": {"type": "text", "text": ""}}]
    events += [
        {"type": "content_block_delta", "index": index, "delta": {"type": "text_delta", "text": p}} for p in parts
    ]
    events.append({"type": "content_block_stop", "index": index})
    return events


START = [
    {
        "type": "message_start",
        "message": {
            "model": DEFAULT_MODEL,
            "usage": {"input_tokens": 321, "cache_read_input_tokens": 5870, "cache_creation_input_tokens": 0},
        },
    }
]


def end(stop_reason="tool_use", output_tokens=42, **delta):
    return [
        {
            "type": "message_delta",
            "delta": {"stop_reason": stop_reason, **delta},
            "usage": {"output_tokens": output_tokens},
        },
        {"type": "message_stop"},
    ]


def provider(**kw):
    return AnthropicComputerUseProvider(model=kw.pop("model", DEFAULT_MODEL), api_key="test-key-123", **kw)


def lines_of(chunks):
    return [ln for ln in "".join(chunks).splitlines() if ln.strip()]


def jpeg(width, height):
    buf = io.BytesIO()
    Image.new("RGB", (width, height), (40, 80, 120)).save(buf, "JPEG")
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Registry, keys and factory
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("vendor", ["anthropic-computer-use", "claude-computer-use"])
def test_registry_names_key_and_coordinate_space(monkeypatch, vendor):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    p = get_provider(f"{vendor}:claude-sonnet-5-5", Config())
    assert isinstance(p, AnthropicComputerUseProvider)
    assert p.name == "anthropic-computer-use:claude-sonnet-5-5"
    assert p.supports_images and not p.supports_audio_in
    assert coordinate_space(p) == "pixels"
    assert _key_vendor(f"{vendor}:claude-opus-5-5") == "anthropic"


def test_missing_key_raises_provider_error():
    async def go():
        p = AnthropicComputerUseProvider(api_key=None)
        with pytest.raises(ProviderError, match="ANTHROPIC_API_KEY"):
            async for _ in p.stream(MSGS, images=[FRAME]):
                pass

    asyncio.run(go())


def test_rejects_unknown_screenshot_delivery():
    with pytest.raises(ValueError):
        AnthropicComputerUseProvider(api_key="k", screenshot_delivery="inline")


# ---------------------------------------------------------------------------
# Request body
# ---------------------------------------------------------------------------


def test_payload_sends_the_frame_as_a_screenshot_result():
    payload, sent = build_payload(DEFAULT_MODEL, MSGS, [FRAME], max_tokens=600, tool_use_id="toolu_ffabc")
    assert sent is not None and (sent.width, sent.height, sent.scale) == (1280, 800, 1.0)
    assert payload["model"] == DEFAULT_MODEL and payload["stream"] is True
    assert payload["max_tokens"] == output_budget(600) > 600
    assert payload["thinking"] == {"type": "adaptive"}
    assert payload["tools"] == [
        {
            "type": TOOLSET_TYPE,
            "configs": {"zoom": {"enabled": False}, "cursor_position": {"enabled": False}},
            "cache_control": {"type": "ephemeral"},
        }
    ]
    system = payload["system"]
    assert len(system) == 1 and system[0]["cache_control"] == {"type": "ephemeral"}
    assert system[0]["text"].startswith("Write command lines.") and system[0]["text"].endswith(TOOLSET_NOTE)

    user, assistant, result = payload["messages"]
    assert user == {"role": "user", "content": [{"type": "text", "text": "Task: search for cats"}]}
    assert assistant == {
        "role": "assistant",
        "content": [
            {"type": "tool_use", "id": "toolu_ffabc", "name": "screenshot", "toolset_name": "computer", "input": {}}
        ],
    }
    assert result["role"] == "user"
    (block,) = result["content"]
    assert block["type"] == "tool_result" and block["tool_use_id"] == "toolu_ffabc"
    assert block["toolset_name"] == "computer"
    assert block["content"][0]["source"]["media_type"] == "image/jpeg"


def test_payload_user_delivery_puts_the_frame_after_the_text():
    payload, _ = build_payload(DEFAULT_MODEL, MSGS, [FRAME], screenshot_delivery="user")
    (user,) = payload["messages"]
    assert [b["type"] for b in user["content"]] == ["text", "image"]


def test_generated_tool_use_ids_are_fresh():
    a, _ = build_payload(DEFAULT_MODEL, MSGS, [FRAME])
    b, _ = build_payload(DEFAULT_MODEL, MSGS, [FRAME])
    id_a = a["messages"][1]["content"][0]["id"]
    assert id_a.startswith("toolu_") and id_a != b["messages"][1]["content"][0]["id"]
    assert a["messages"][2]["content"][0]["tool_use_id"] == id_a


def test_inspect_crops_follow_the_screenshot_result():
    crop = Frame(jpeg=b"crop", width=640, height=400, t=1.0, label="inspect (0, 0, 320, 200)")
    payload, sent = build_payload(DEFAULT_MODEL, MSGS, [FRAME, crop], tool_use_id="toolu_ffx")
    assert screen_index([FRAME, crop]) == 0
    assert sent is not None and sent.width == 1280
    user, _, result = payload["messages"]
    assert [b["type"] for b in user["content"]] == ["text"]
    # The screen in the result, the crop after it and outside it.
    assert [b["type"] for b in result["content"]] == ["tool_result", "image"]
    assert result["content"][0]["content"][0]["source"]["data"] == FRAME.b64()
    assert result["content"][1]["source"]["data"] == base64.b64encode(b"crop").decode()


def outgoing_images(payload):
    """Image bytes in the order the model reads them, tool results included."""
    out = []
    for m in payload["messages"]:
        for b in m["content"]:
            if b["type"] == "image":
                out.append(base64.b64decode(b["source"]["data"]))
            elif b["type"] == "tool_result":
                out += [base64.b64decode(x["source"]["data"]) for x in b["content"] if x["type"] == "image"]
    return out


@pytest.mark.parametrize("delivery", ["tool_result", "user"])
@pytest.mark.parametrize("screens", [1, 2, 3])
@pytest.mark.parametrize("crops", [0, 1, 2])
def test_images_keep_the_brains_order_so_its_numbering_names_the_screen(delivery, screens, crops):
    # The brain sends list(frames) + inspect crops and tells the model "Use
    # image len(frames) for screen coordinates. Image len(frames)+1 shows ...".
    frames = [Frame(jpeg=f"frame{i}".encode(), width=1280, height=800, t=float(i)) for i in range(screens)]
    zooms = [
        Frame(jpeg=f"crop{i}".encode(), width=640, height=400, t=9.0, label=f"inspect (0, 0, {i + 10}, 10)")
        for i in range(crops)
    ]
    images = frames + zooms
    payload, sent = build_payload(DEFAULT_MODEL, MSGS, images, screenshot_delivery=delivery)
    order = outgoing_images(payload)
    assert order == [f.jpeg for f in images]
    assert order[screens - 1] == sent.jpeg == frames[-1].jpeg  # image N (1-based N = screens) is the screen
    if delivery == "tool_result":
        result = payload["messages"][2]["content"][0]
        assert [base64.b64decode(x["source"]["data"]) for x in result["content"]] == [frames[-1].jpeg]


def test_no_images_sends_no_screenshot_turn():
    payload, sent = build_payload(DEFAULT_MODEL, MSGS, [])
    assert sent is None and [m["role"] for m in payload["messages"]] == ["user"]


@pytest.mark.parametrize(
    ("model", "has_fallbacks"),
    [
        ("claude-opus-5-5", True),
        ("claude-sonnet-5-5", True),
        ("claude-fable-5-2", True),
        ("claude-haiku-5-5", False),  # rejects the parameter
        ("claude-opus-4-8", False),
    ],
)
def test_fallbacks_only_for_models_that_take_them(model, has_fallbacks):
    payload, _ = build_payload(model, MSGS, [FRAME])
    assert ("fallbacks" in payload) is has_fallbacks
    if has_fallbacks:
        assert payload["fallbacks"] == "default"
    off, _ = build_payload(model, MSGS, [FRAME], fallbacks=False)
    assert "fallbacks" not in off


def test_effort_goes_in_output_config():
    payload, _ = build_payload(DEFAULT_MODEL, MSGS, [FRAME], effort="low")
    assert payload["output_config"] == {"effort": "low"}
    assert "output_config" not in build_payload(DEFAULT_MODEL, MSGS, [FRAME])[0]


# ---------------------------------------------------------------------------
# Image limits and coordinate scaling
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("size", [(3840, 2160), (5120, 2880), (2000, 2000), (3000, 400)])
def test_fitted_size_stays_inside_the_image_limits(size):
    w, h = fitted_size(*size)
    assert max(w, h) <= MAX_LONG_EDGE and visual_tokens(w, h) <= MAX_VISUAL_TOKENS
    assert abs(w / h - size[0] / size[1]) < 0.02


def test_frames_that_fit_are_sent_unchanged():
    sent = fit_frame(FRAME)
    assert sent.jpeg is FRAME.jpeg and sent.scale == 1.0


def test_a_big_frame_is_resized_and_coordinates_map_back():
    big = Frame(jpeg=jpeg(3840, 2160), width=3840, height=2160, t=0.0)
    sent = fit_frame(big)
    assert (sent.width, sent.height) == fitted_size(3840, 2160)
    assert Image.open(io.BytesIO(sent.jpeg)).size == (sent.width, sent.height)
    m = _Mapper(sent, 3840, 2160, None)
    x, y = sent.width / 2, sent.height / 2
    (line,) = m.lines("left_click", {"coordinate": [x, y]})
    _, px, py = line.split()
    assert abs(int(px) - 1920) <= 2 and abs(int(py) - 1080) <= 2


# ---------------------------------------------------------------------------
# Member tool calls -> command lines
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "data", "expected"),
    [
        ("left_click", {"coordinate": [640, 60]}, ["click 640 60"]),
        ("right_click", {"coordinate": [10, 20]}, ["click 10 20 right"]),
        ("middle_click", {"coordinate": [10, 20]}, ["click 10 20 middle"]),
        ("double_click", {"coordinate": [10, 20]}, ["double 10 20"]),
        ("triple_click", {"coordinate": [10, 20]}, ["click 10 20 left x3"]),
        (
            "left_click",
            {"coordinate": [500, 300], "text": "shift"},
            ["hold shift", "click 500 300", "release shift"],
        ),
        (
            "left_click",
            {"coordinate": [5, 6], "text": "ctrl+shift"},
            ["hold control", "hold shift", "click 5 6", "release shift", "release control"],
        ),
        ("mouse_move", {"coordinate": [100, 200]}, ["move 100 200"]),
        ("left_click_drag", {"start_coordinate": [200, 300], "coordinate": [600, 300]}, ["drag 200 300 600 300"]),
        ("left_mouse_down", {}, ["hold mouse left"]),
        ("left_mouse_up", {}, ["release mouse"]),
        (
            "scroll",
            {"coordinate": [500, 400], "scroll_direction": "down", "scroll_amount": 3},
            ["scroll 500 400 0 360"],
        ),
        ("scroll", {"coordinate": [500, 400], "scroll_direction": "up", "scroll_amount": 1}, ["scroll 500 400 0 -120"]),
        ("scroll", {"coordinate": [5, 6], "scroll_direction": "left", "scroll_amount": 2}, ["scroll 5 6 -240 0"]),
        ("scroll", {"scroll_direction": "right", "scroll_amount": 1}, ["scroll 640 400 120 0"]),
        ("type", {"text": "pictures of cats"}, ['type "pictures of cats"']),
        ("type", {"text": 'say "hi"\nnext'}, ['type "say \\"hi\\"\\nnext"']),
        ("key", {"text": "Return"}, ["press return"]),
        ("key", {"text": "super+c"}, ["press cmd+c"]),
        ("key", {"text": "ctrl+s"}, ["press control+s"]),
        ("key", {"text": "Tab", "repeat": 4}, ["press tab"] * 4),
        ("key", {"text": "Page_Down"}, ["press pagedown"]),
        ("hold_key", {"text": "shift", "duration": 1.5}, ["hold shift", "wait 1500", "release shift"]),
        ("wait", {"duration": 2}, ["wait 2000"]),
        ("wait", {"duration": 300}, ["wait 10000"]),
        ("screenshot", {}, []),
    ],
)
def test_member_mapping(name, data, expected):
    lines = _Mapper(None, W, H, None).lines(name, data)
    assert lines == expected
    for line in lines:
        assert isinstance(parse_line(line, width=W, height=H), Command), line


def test_long_text_is_split_at_the_type_limit():
    from freefall.commands import MAX_TYPE_CHARS

    lines = _Mapper(None, W, H, None).lines("type", {"text": "a" * (MAX_TYPE_CHARS + 5)})
    assert len(lines) == 2
    for line in lines:
        assert isinstance(parse_line(line, width=W, height=H), Command)


def test_key_repeat_is_capped():
    assert len(_Mapper(None, W, H, None).lines("key", {"text": "Down", "repeat": 1000})) == 100


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("left_click", {"coordinate": [5000, 10]}),  # outside the screenshot
        ("left_click", {"coordinate": "10,20"}),
        ("left_click", {"coordinate": [float("nan"), 1]}),
        ("left_click", {}),  # no coordinate and no known pointer
        ("left_click_drag", {"start_coordinate": [1, 2]}),
        ("key", {"text": "NoSuchKey"}),
        ("left_click", {"coordinate": [1, 2], "text": "hyper"}),
        ("type", {"text": ""}),
        ("scroll", {"coordinate": [1, 2], "scroll_direction": "sideways"}),
        ("zoom", {"region": [0, 0, 10, 10]}),  # withheld
        ("cursor_position", {}),  # withheld
        ("teleport", {}),
    ],
)
def test_unusable_calls_become_say_lines(name, data):
    (line,) = _Mapper(None, W, H, None).lines(name, data)
    assert line.startswith('say "')
    assert isinstance(parse_line(line, width=W, height=H), Command)


def test_a_click_without_a_point_uses_the_pointer():
    m = _Mapper(None, W, H, (300, 400))
    assert m.lines("left_click", {}) == ["click 300 400"]
    m.lines("mouse_move", {"coordinate": [10, 20]})
    assert m.lines("double_click", {}) == ["double 10 20"]
    assert m.lines("scroll", {"scroll_direction": "down", "scroll_amount": 1}) == ["scroll 10 20 0 120"]


def test_cursor_from_reads_the_brain_context():
    msgs = [Message("system", "x"), Message("user", "Task: t\nCursor at: 12 34\nHeld modifiers: none")]
    assert cursor_from(msgs, W, H) == (12, 34)
    assert cursor_from([Message("user", "Cursor at: 9999 1")], W, H) is None
    assert cursor_from([Message("user", "Task: t")], W, H) is None


# ---------------------------------------------------------------------------
# Streaming
# ---------------------------------------------------------------------------


def test_stream_maps_a_batch_and_passes_text_lines_through():
    events = (
        START
        + text_block(0, 'open "Saf', 'ari"')  # no trailing newline: the adapter ends the line
        + tool_use(1, "left_click", ['{"coord', 'inate": [640, ', "60]}"])
        + tool_use(2, "type", ['{"text": "pictures of cats"}'])
        + tool_use(3, "key", ['{"text": "Return"}'])
        + tool_use(4, "screenshot", [])
        + text_block(5, 'done "searched"\n')
        + end()
    )
    p = provider()
    seen, chunks = run_stream(p, events)
    assert lines_of(chunks) == [
        'open "Safari"',
        "click 640 60",
        'type "pictures of cats"',
        "press return",
        'done "searched"',
    ]
    for line in lines_of(chunks):
        assert isinstance(parse_line(line, width=W, height=H), Command), line

    (req,) = seen
    assert req.url.path.endswith("/messages")
    assert req.headers["x-api-key"] == "test-key-123"
    assert req.headers["anthropic-version"] == "2023-06-01"
    assert req.headers["anthropic-beta"] == FALLBACK_BETA
    body = json.loads(req.content)
    assert body["tools"][0]["type"] == TOOLSET_TYPE and body["fallbacks"] == "default"
    assert p.timing.input_tokens == 321 and p.timing.output_tokens == 42
    assert p.timing.cache_read_tokens == 5870 and p.timing.cache_write_tokens == 0
    assert p.timing.first_token_at is not None and p.timing.done_at is not None
    assert not p.timing.truncated


def test_no_beta_header_without_fallbacks():
    seen, _ = run_stream(provider(model="claude-haiku-5-5"), START + end("end_turn"))
    assert "anthropic-beta" not in seen[0].headers
    assert "fallbacks" not in json.loads(seen[0].content)


def test_thinking_blocks_never_reach_the_lines():
    events = (
        START
        + [
            {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "secret plan"}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "signature_delta", "signature": "sig"}},
            {"type": "content_block_stop", "index": 0},
        ]
        + tool_use(1, "left_click", ['{"coordinate": [1, 2]}'])
        + end()
    )
    _, chunks = run_stream(provider(), events)
    assert "secret plan" not in "".join(chunks)
    assert lines_of(chunks) == ["click 1 2"]


def test_a_fallback_after_output_stops_the_turn():
    events = (
        START
        + tool_use(0, "left_click", ['{"coordinate": [1, 2]}'])
        + [
            {
                "type": "content_block_start",
                "index": 1,
                "content_block": {
                    "type": "fallback",
                    "from": {"model": DEFAULT_MODEL},
                    "to": {"model": "claude-opus-4-8"},
                },
            },
            {"type": "content_block_stop", "index": 1},
        ]
        + tool_use(2, "left_click", ['{"coordinate": [1, 2]}'])  # the new model plans the same click again
        + end()
    )
    _, chunks = run_stream(provider(), events)
    lines = lines_of(chunks)
    assert lines[0] == "click 1 2"
    assert len(lines) == 2 and lines[1].startswith('say "The model changed mid-reply')


def test_a_fallback_before_any_output_is_seamless():
    events = (
        START
        + [
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {
                    "type": "fallback",
                    "from": {"model": DEFAULT_MODEL},
                    "to": {"model": "claude-opus-4-8"},
                },
            },
            {"type": "content_block_stop", "index": 0},
        ]
        + tool_use(1, "left_click", ['{"coordinate": [1, 2]}'])
        + end()
    )
    _, chunks = run_stream(provider(), events)
    assert lines_of(chunks) == ["click 1 2"]


def test_a_refusal_becomes_a_say_line():
    events = START + end("refusal", stop_details={"type": "refusal", "category": "cyber"})
    _, chunks = run_stream(provider(), events)
    (line,) = lines_of(chunks)
    assert line == 'say "Claude declined this request (cyber)"'


def test_max_tokens_marks_the_reply_truncated():
    events = START + text_block(0, "click 1 ") + end("max_tokens")
    p = provider()
    run_stream(p, events)
    assert p.timing.truncated


def test_a_text_block_that_ends_mid_line_is_not_ended_by_the_adapter():
    # A line cut at max_tokens must reach the brain unfinished, so its
    # truncation guard drops it ("wait 12" may be "wait 1200" cut short).
    events = START + text_block(0, 'say "Ready"\nwait 12') + end("max_tokens")
    p = provider()
    _, chunks = run_stream(p, events)
    assert "".join(chunks) == 'say "Ready"\nwait 12'
    assert p.timing.truncated


def test_the_next_block_ends_a_text_line_left_open():
    events = START + text_block(0, 'open "Safari"') + text_block(1, 'done "ok"') + end("end_turn")
    _, chunks = run_stream(provider(), events)
    assert "".join(chunks) == 'open "Safari"\ndone "ok"'
    events = START + text_block(0, 'open "Safari"') + tool_use(1, "left_click", ['{"coordinate": [1, 2]}']) + end()
    _, chunks = run_stream(provider(), events)
    assert "".join(chunks) == 'open "Safari"\nclick 1 2\n'


def test_the_planner_loop_never_runs_a_line_cut_at_max_tokens(monkeypatch):
    from brain_host import as_brain_host

    from freefall.act.executor import Executor
    from freefall.act.quartz import DryRunBackend
    from freefall.brain import Brain, BrainConfig
    from freefall.capture.ring import FrameRing
    from freefall.clock import SessionClock
    from freefall.decide.fake import FakeDecider
    from freefall.safety.gate import SafetyGate
    from freefall.safety.killswitch import KillSwitch
    from freefall.types import DisplayGeometry

    as_brain_host(monkeypatch, "macos")
    events = START + text_block(0, 'say "Ready"\nwait 12') + end("max_tokens")
    clock, ring, ks = SessionClock(), FrameRing(), KillSwitch()
    ring.push(Frame(FRAME.jpeg, W, H, clock.now(), display=DisplayGeometry(1, 0, 0, W, H, 1.0)))
    decider = FakeDecider({"risk": 0, "step_done": 0.9})
    brain = Brain(
        provider=provider(),
        decider=decider,
        ring=ring,
        executor=Executor(DryRunBackend(), clock, ks),
        gate=SafetyGate(decider, platform="macos"),
        clock=clock,
        killswitch=ks,
        config=BrainConfig(max_turns=1, dry_run=True, platform="macos"),
        printer=lambda msg: None,
    )
    with mock_http(lambda request: sse_response(events)):
        result = asyncio.run(brain.run("test"))
    commands = [t.command for t in result.timings]
    assert 'say "Ready"' in commands
    assert not [c for c in commands if c.startswith("wait")]


def test_unreadable_input_and_foreign_tools_become_say_lines():
    events = (
        START
        + tool_use(0, "left_click", ['{"coordinate": [1, '])
        + tool_use(1, "lookup", ['{"q": "x"}'], toolset=None)
        + end()
    )
    _, chunks = run_stream(provider(), events)
    first, second = lines_of(chunks)
    assert first.startswith('say "Claude sent unreadable input for left_click')
    assert second.startswith('say "Claude called a tool Freefall does not have: lookup')


def test_the_pointer_from_the_context_is_used_for_bare_clicks():
    msgs = [MSGS[0], Message("user", "Task: t\nCursor at: 50 60")]
    events = START + tool_use(0, "left_click", ["{}"]) + end()
    _, chunks = run_stream(provider(), events, messages=msgs)
    assert lines_of(chunks) == ["click 50 60"]


def test_stream_error_event_raises():
    events = START + [{"type": "error", "error": {"type": "overloaded_error"}}]
    with pytest.raises(ProviderError, match="overloaded_error"):
        run_stream(provider(), events)


def test_stream_without_message_stop_raises():
    events = START + tool_use(0, "left_click", ['{"coordinate": [1, 2]}'])
    with pytest.raises(ProviderError, match="message_stop"):
        run_stream(provider(), events)


def test_http_error_does_not_leak_the_key():
    def handle(request):
        return httpx.Response(401, json={"type": "error", "error": {"type": "authentication_error"}})

    async def go():
        p = AnthropicComputerUseProvider(api_key="do-not-leak-me")
        with pytest.raises(ProviderError) as exc:
            async for _ in p.stream(MSGS, images=[FRAME]):
                pass
        assert "do-not-leak-me" not in str(exc.value)
        assert exc.value.status == 401

    with mock_http(handle):
        asyncio.run(go())
