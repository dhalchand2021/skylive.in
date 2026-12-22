"""Anthropic computer use (Messages API, streaming SSE over httpx).

Declares the `computer_toolset_20260801` toolset and turns each member tool
call Claude makes (`left_click`, `type`, `key`, `scroll`, ...) into Freefall
command lines the moment its input is complete, so the first click runs while
Claude is still writing the next one. Every line goes through the same safety
gate and mode as any other planner's lines.

Text Claude writes is passed through unchanged: the lines only Freefall has
(`open "Safari"`, `done "..."`, `say`, `task`, `note`, `inspect` and the `#N`
element commands) keep working next to the native actions.

One planning turn is one request, as for every provider: the brain sends the
task, its feedback and the newest screen frame each turn, and no conversation
is kept here. The frame goes in as the result of a `screenshot` call (one
assistant `tool_use` and one `tool_result` built by this adapter), the way
the toolset returns screens: the API checks it against the model's image
limits instead of resizing it, so Claude's coordinates are pixels of the frame
that was sent, and the prompt-injection classifiers that scan computer-use
tool results see it. `screenshot_delivery="user"` sends the frame in the user
message instead.

`zoom` and `cursor_position` are withheld (`configs`): a one-request turn
cannot answer them. A `screenshot` call becomes no line, because the next
turn brings a fresh frame. Anything else that cannot be mapped becomes a
`say` line and is never dropped silently.
"""

from __future__ import annotations

import io
import json
import math
import re
import secrets
from dataclasses import dataclass
from typing import Any, AsyncIterator, Mapping, Sequence

from ..commands import MAX_TYPE_CHARS, MAX_WAIT_MS
from ..instant import NOTCH_PX
from ._http import sse_json
from .base import Frame, Message, ProviderError, StreamTiming, ToolSpec
from .gemini_computer_use import format_say, normalize_gemini_key, quote_arg

DEFAULT_MODEL = "claude-opus-5-5"
DEFAULT_BASE_URL = "https://api.anthropic.com/v1"
API_VERSION = "2023-06-01"
TOOLSET_TYPE = "computer_toolset_20260801"
TOOLSET_NAME = "computer"
# A one-request turn has no second round trip to answer these with.
WITHHELD_MEMBERS = ("zoom", "cursor_position")

# Server-side fallback: a request the model's safety classifiers decline runs
# again on the model Anthropic recommends for that category. Claude Haiku 5.5
# rejects the parameter, so it goes only to the models that take it.
FALLBACK_BETA = "server-side-fallback-2026-07-01"
_FALLBACK_MODEL_PREFIXES = ("claude-opus-5", "claude-sonnet-5-5", "claude-fable-5", "claude-mythos-5")

# Adaptive thinking counts against max_tokens; the brain's budget (600 by
# default) is for the visible reply, so a thinking turn gets headroom.
THINKING_HEADROOM = 4096
MAX_OUTPUT_CAP = 32_768

# The image limits of every model that takes the toolset: 2,576 px on the
# long edge and 4,784 visual tokens of 28x28 px. The API rejects a bigger
# tool-result image, so a frame over them is resized here first.
MAX_LONG_EDGE = 2576
MAX_VISUAL_TOKENS = 4784
PATCH_PX = 28

MAX_SCROLL_CLICKS = 30
MAX_KEY_REPEAT = 100

# Added to the planner prompt: how the toolset and the text lines work together.
# Without the "instead of" and "command lines only" parts, Claude Sonnet 5.5
# wrote click and type as text lines in every live try (3 of 3); with them it
# called the tools (3 of 3), as Claude Opus 5.5 and Claude Haiku 5.5 already did.
TOOLSET_NOTE = (
    "\n\nComputer tools: this computer also has the computer toolset, and it is how you click, type, press keys, "
    "scroll, drag and move the pointer here. Call its members (left_click, double_click, right_click, type, key, "
    "scroll, left_click_drag, mouse_move, wait and the rest) instead of writing click, double, type, press, "
    'scroll, drag or move lines; "command lines only" includes these tool calls. Tool coordinates are pixels in '
    "the screenshot from the screenshot call, origin top-left. Write the lines that have no tool as plain text, "
    'one per line: open, done, say, task, note, inspect and the element commands (press #N, type #N "text", '
    "focus #N). Freefall runs text lines and tool calls in the order you write them. Freefall takes a new "
    "screenshot after your actions and sends it with the next turn, so finish the actions for this step instead "
    "of calling screenshot. For keyboard shortcuts use the modifier the lines above name for this computer; on "
    "macOS, Command is super."
)

_CURSOR_LINE = re.compile(r"^Cursor at: (-?\d+) (-?\d+)$", re.M)
_CLICKS = {
    "left_click": "click {x} {y}",
    "right_click": "click {x} {y} right",
    "middle_click": "click {x} {y} middle",
    "double_click": "double {x} {y}",
    "triple_click": "click {x} {y} left x3",
}


@dataclass(frozen=True)
class SentImage:
    """The screen frame as sent: its bytes, size and the scale from frame pixels."""

    jpeg: bytes
    width: int
    height: int
    scale: float = 1.0  # sent pixels per frame pixel


def visual_tokens(width: int, height: int) -> int:
    return math.ceil(width / PATCH_PX) * math.ceil(height / PATCH_PX)


def fits_image_limits(width: int, height: int) -> bool:
    return max(width, height) <= MAX_LONG_EDGE and visual_tokens(width, height) <= MAX_VISUAL_TOKENS


def fitted_size(width: int, height: int) -> tuple[int, int]:
    """The largest size with the frame's aspect ratio inside the image limits."""
    if width <= 0 or height <= 0:
        raise ValueError(f"screenshot dimensions must be positive, got {width}x{height}")
    if fits_image_limits(width, height):
        return width, height
    scale = min(
        MAX_LONG_EDGE / max(width, height), math.sqrt(MAX_VISUAL_TOKENS * PATCH_PX * PATCH_PX / (width * height))
    )
    w, h = max(1, int(width * scale)), max(1, int(height * scale))
    while not fits_image_limits(w, h):  # rounding up to whole patches can still be one patch over
        scale *= 0.98
        w, h = max(1, int(width * scale)), max(1, int(height * scale))
    return w, h


def fit_frame(frame: Frame) -> SentImage:
    """The frame as Claude may see it: unchanged when it fits the image limits
    (Freefall's frames are at most 1280 px), else resized with its aspect ratio."""
    w, h = fitted_size(frame.width, frame.height)
    if (w, h) == (frame.width, frame.height):
        return SentImage(frame.jpeg, frame.width, frame.height)
    from PIL import Image

    img = Image.open(io.BytesIO(frame.jpeg)).convert("RGB").resize((w, h))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    return SentImage(buf.getvalue(), w, h, scale=w / frame.width)


def screen_index(images: Sequence[Frame]) -> int:
    """The screen frame among the turn's images: the last one that is not an
    `inspect` crop (the brain appends crops after the frames)."""
    for i in range(len(images) - 1, -1, -1):
        if not images[i].label.startswith("inspect"):
            return i
    return len(images) - 1


def supports_fallbacks(model: str) -> bool:
    return model.startswith(_FALLBACK_MODEL_PREFIXES)


def output_budget(max_tokens: int) -> int:
    return max(max_tokens, min(max_tokens + THINKING_HEADROOM, MAX_OUTPUT_CAP))


def _image_block(jpeg: bytes) -> dict[str, Any]:
    import base64

    return {
        "type": "image",
        "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(jpeg).decode("ascii")},
    }


def build_payload(
    model: str,
    messages: list[Message],
    images: Sequence[Frame],
    *,
    max_tokens: int = 600,
    effort: str | None = None,
    fallbacks: bool = True,
    screenshot_delivery: str = "tool_result",
    tool_use_id: str | None = None,
) -> tuple[dict[str, Any], SentImage | None]:
    """The Messages API body for one planning turn, and the screen frame as sent."""
    system = "\n\n".join(m.content for m in messages if m.role == "system" and m.content) + TOOLSET_NOTE
    convo: list[dict[str, Any]] = [
        {"role": m.role, "content": [{"type": "text", "text": m.content}]}
        for m in messages
        if m.role != "system" and m.content
    ]
    if not convo or convo[-1]["role"] != "user":
        convo.append({"role": "user", "content": [{"type": "text", "text": "Choose the next actions."}]})

    sent: SentImage | None = None
    if images:
        idx = screen_index(images)
        sent = fit_frame(images[idx])
        # The images keep the brain's order (earlier frames, the screen, then
        # `inspect` crops), because its feedback numbers them that way ("Use
        # image N for screen coordinates"). Text first: the target description
        # before the image helps click accuracy.
        before = [_image_block(f.jpeg) for f in images[:idx]]
        after = [_image_block(f.jpeg) for f in images[idx + 1 :]]
        convo[-1]["content"].extend(before)
        if screenshot_delivery == "user":
            convo[-1]["content"].extend([_image_block(sent.jpeg), *after])
        else:
            tid = tool_use_id or f"toolu_ff{secrets.token_hex(12)}"
            convo.append(
                {
                    "role": "assistant",
                    "content": [
                        {"type": "tool_use", "id": tid, "name": "screenshot", "toolset_name": TOOLSET_NAME, "input": {}}
                    ],
                }
            )
            convo.append(
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": tid,
                            "toolset_name": TOOLSET_NAME,
                            "content": [_image_block(sent.jpeg)],
                        },
                        # Crops after the result, outside it: the screenshot's
                        # pixels stay the only coordinate space.
                        *after,
                    ],
                }
            )

    payload: dict[str, Any] = {
        "model": model,
        "max_tokens": output_budget(max_tokens),
        "stream": True,
        # Breakpoints after the toolset (about 4,500 tokens) and the planner
        # prompt: both repeat every turn.
        "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        "messages": convo,
        "tools": [
            {
                "type": TOOLSET_TYPE,
                "configs": {m: {"enabled": False} for m in WITHHELD_MEMBERS},
                "cache_control": {"type": "ephemeral"},
            }
        ],
        "thinking": {"type": "adaptive"},
    }
    if effort:
        payload["output_config"] = {"effort": effort}
    if fallbacks and supports_fallbacks(model):
        payload["fallbacks"] = "default"
    return payload, sent


class _Mapper:
    """Turns member tool calls into command lines for one reply. Coordinates
    are in the sent image; lines are in frame pixels."""

    def __init__(self, sent: SentImage | None, frame_w: int, frame_h: int, pointer: tuple[int, int] | None):
        self.sent = sent
        self.w, self.h = frame_w, frame_h
        self.pointer = pointer  # frame pixels, tracked across the reply

    def _point(self, raw: Any) -> tuple[int, int] | None:
        if not isinstance(raw, (list, tuple)) or len(raw) != 2:
            return None
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in raw):
            return None
        scale = self.sent.scale if self.sent else 1.0
        sw, sh = (self.sent.width, self.sent.height) if self.sent else (self.w, self.h)
        x, y = float(raw[0]), float(raw[1])
        if not (0 <= x < sw + 1 and 0 <= y < sh + 1):
            return None
        px = max(0, min(self.w - 1, int(round(x / scale))))
        py = max(0, min(self.h - 1, int(round(y / scale))))
        return px, py

    def _target(self, data: Mapping[str, Any], key: str = "coordinate") -> tuple[int, int] | None:
        """The member's coordinate, or the pointer when it gives none."""
        if key in data and data[key] is not None:
            return self._point(data[key])
        return self.pointer

    @staticmethod
    def _keys(raw: Any) -> list[str] | None:
        """ "ctrl+shift" -> ["control", "shift"]; None if any key is unknown."""
        if not isinstance(raw, str) or not raw.strip():
            return None
        text = raw.strip()
        parts = [text] if text == "+" else [p for p in text.split("+") if p]
        keys = [normalize_gemini_key(p) for p in parts]
        return None if not keys or any(k is None for k in keys) else keys  # type: ignore[return-value]

    def _with_modifiers(self, data: Mapping[str, Any], name: str, lines: list[str]) -> list[str]:
        if not data.get("text"):
            return lines
        mods = self._keys(data["text"])
        if mods is None:
            return [say(f"Claude asked for {name} with unknown modifier keys {data['text']!r}")]
        return [f"hold {k}" for k in mods] + lines + [f"release {k}" for k in reversed(mods)]

    def lines(self, name: str, data: Any) -> list[str]:
        data = data if isinstance(data, Mapping) else {}
        if name == "screenshot":
            return []  # the next turn brings a new frame
        if name in _CLICKS:
            pt = self._target(data)
            if pt is None:
                return [say(f"Claude asked for {name} without a usable point")]
            self.pointer = pt
            return self._with_modifiers(data, name, [_CLICKS[name].format(x=pt[0], y=pt[1])])
        if name == "mouse_move":
            pt = self._target(data)
            if pt is None:
                return [say("Claude asked to move the pointer without a usable point")]
            self.pointer = pt
            return [f"move {pt[0]} {pt[1]}"]
        if name == "left_click_drag":
            start = self._target(data, "start_coordinate")
            end = self._point(data.get("coordinate"))
            if start is None or end is None:
                return [say("Claude asked for a drag without usable points")]
            self.pointer = end
            return self._with_modifiers(data, name, [f"drag {start[0]} {start[1]} {end[0]} {end[1]}"])
        if name == "left_mouse_down":
            return ["hold mouse left"]
        if name == "left_mouse_up":
            return ["release mouse"]
        if name == "scroll":
            return self._scroll(data)
        if name == "type":
            text = data.get("text")
            if not isinstance(text, str) or not text:
                return [say("Claude asked to type nothing")]
            return [f"type {quote_arg(text[i : i + MAX_TYPE_CHARS])}" for i in range(0, len(text), MAX_TYPE_CHARS)]
        if name == "key":
            keys = self._keys(data.get("text"))
            if keys is None:
                return [say(f"Claude asked for an unknown key {data.get('text')!r}")]
            repeat = data.get("repeat", 1)
            if isinstance(repeat, bool) or not isinstance(repeat, int):
                repeat = 1
            return [f"press {'+'.join(keys)}"] * max(1, min(MAX_KEY_REPEAT, repeat))
        if name == "hold_key":
            keys = self._keys(data.get("text"))
            if keys is None:
                return [say(f"Claude asked to hold an unknown key {data.get('text')!r}")]
            ms = _ms(data.get("duration"))
            return [f"hold {k}" for k in keys] + [f"wait {ms}"] + [f"release {k}" for k in reversed(keys)]
        if name == "wait":
            return [f"wait {_ms(data.get('duration'))}"]
        return [say(f"Claude asked for {name}, which Freefall cannot run in one turn")]

    def _scroll(self, data: Mapping[str, Any]) -> list[str]:
        pt = self._target(data) or (self.w // 2, self.h // 2)
        clicks = data.get("scroll_amount", 3)
        if isinstance(clicks, bool) or not isinstance(clicks, (int, float)) or not math.isfinite(clicks):
            clicks = 3
        px = max(1, min(MAX_SCROLL_CLICKS, int(round(clicks)))) * NOTCH_PX
        direction = str(data.get("scroll_direction", "down")).strip().lower()
        delta = {"down": (0, px), "up": (0, -px), "right": (px, 0), "left": (-px, 0)}.get(direction)
        if delta is None:
            return [say(f"Claude asked to scroll in an unknown direction {direction!r}")]
        self.pointer = pt
        return self._with_modifiers(data, "scroll", [f"scroll {pt[0]} {pt[1]} {delta[0]} {delta[1]}"])


def _ms(seconds: Any) -> int:
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not math.isfinite(seconds):
        seconds = 1
    return max(0, min(MAX_WAIT_MS, int(round(float(seconds) * 1000))))


def say(text: str) -> str:
    return format_say(text)


def cursor_from(messages: Sequence[Message], width: int, height: int) -> tuple[int, int] | None:
    """The pointer the brain reported this turn (`Cursor at: X Y`, frame pixels)."""
    for m in reversed(messages):
        if m.role != "user":
            continue
        found = _CURSOR_LINE.findall(m.content)
        if found:
            x, y = (int(v) for v in found[-1])
            if 0 <= x < width and 0 <= y < height:
                return x, y
            return None
    return None


class AnthropicComputerUseProvider:
    """Drives Claude with the computer toolset and emits command lines."""

    supports_images = True
    supports_audio_in = False
    coordinate_space = "pixels"  # Claude points in pixels of the sent frame; this adapter maps them back

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        api_key: str | None = None,
        base_url: str = DEFAULT_BASE_URL,
        *,
        effort: str | None = None,
        fallbacks: bool = True,
        screenshot_delivery: str = "tool_result",
        default_width: int = 1280,
        default_height: int = 800,
    ) -> None:
        if screenshot_delivery not in ("tool_result", "user"):
            raise ValueError(f"screenshot_delivery must be 'tool_result' or 'user', got {screenshot_delivery!r}")
        self.model = model or DEFAULT_MODEL
        self.name = f"anthropic-computer-use:{self.model}"
        self._key = api_key
        self.base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")
        self.effort = effort
        self.fallbacks = fallbacks
        self.screenshot_delivery = screenshot_delivery
        self.default_width = default_width
        self.default_height = default_height
        self.timing = StreamTiming()

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),  # the toolset is the tool surface; extra tools are not declared
        max_tokens: int = 600,
    ) -> AsyncIterator[str]:
        if not self._key:
            raise ProviderError("no Anthropic API key (set ANTHROPIC_API_KEY)")
        self.timing = StreamTiming()
        payload, sent = build_payload(
            self.model,
            messages,
            images,
            max_tokens=max_tokens,
            effort=self.effort,
            fallbacks=self.fallbacks,
            screenshot_delivery=self.screenshot_delivery,
        )
        screen = images[screen_index(images)] if images else None
        width = screen.width if screen else self.default_width
        height = screen.height if screen else self.default_height
        mapper = _Mapper(sent, width, height, cursor_from(messages, width, height))

        headers = {"x-api-key": self._key, "anthropic-version": API_VERSION, "content-type": "application/json"}
        if "fallbacks" in payload:
            headers["anthropic-beta"] = FALLBACK_BETA

        blocks: dict[int, dict[str, Any]] = {}
        # The text yielded so far ends a line. A text block that ends mid-line
        # is not ended here: the separator goes out only with the next block's
        # output, so a last line cut at max_tokens stays in the brain's buffer
        # and is never run (brain/loop.py, "reply cut at the token limit").
        at_line_start = True
        yielded = False

        async for ev in sse_json(
            f"{self.base_url}/messages",
            headers=headers,
            payload=payload,
            timing=self.timing,
            base_url=self.base_url,
            model_spec=self.name,
        ):
            kind = ev.get("type")
            if kind == "content_block_start":
                index = ev.get("index")
                block = ev.get("content_block")
                if not isinstance(block, dict):
                    raise ProviderError("Anthropic sent an invalid content block")
                btype = block.get("type")
                if btype == "fallback":
                    # Another model takes over mid-reply. Lines already sent may
                    # have run; the new model may plan them again, so this turn
                    # stops and the next one starts from a fresh frame.
                    if yielded:
                        out = (
                            ("" if at_line_start else "\n")
                            + say("The model changed mid-reply; Freefall looks at the screen again")
                            + "\n"
                        )
                        self.timing.mark_token()
                        yield out
                        self.timing.mark_done()
                        return
                    continue
                blocks[index] = {
                    "type": btype,
                    "name": block.get("name"),
                    "toolset": block.get("toolset_name"),
                    "json": [],
                    "started": False,  # this text block has yielded text
                }
                if btype == "text" and isinstance(block.get("text"), str) and block["text"]:
                    self.timing.mark_token()
                    yielded = True
                    blocks[index]["started"] = True
                    out = ("" if at_line_start else "\n") + block["text"]  # an earlier block ended mid-line
                    at_line_start = out.endswith("\n")
                    yield out
            elif kind == "content_block_delta":
                delta = ev.get("delta")
                if not isinstance(delta, dict):
                    raise ProviderError("Anthropic sent an invalid content block delta")
                dtype = delta.get("type")
                if dtype == "text_delta":
                    text = delta.get("text")
                    if not isinstance(text, str):
                        raise ProviderError("Anthropic sent an invalid content block delta")
                    if text:
                        entry = blocks.get(ev.get("index"))
                        new_block = entry is not None and not entry["started"]
                        if entry is not None:
                            entry["started"] = True
                        out = ("\n" if new_block and not at_line_start else "") + text
                        self.timing.mark_token()
                        yielded = True
                        at_line_start = out.endswith("\n")
                        yield out
                elif dtype == "input_json_delta":
                    entry = blocks.get(ev.get("index"))
                    part = delta.get("partial_json")
                    if entry is not None and isinstance(part, str):
                        entry["json"].append(part)
            elif kind == "content_block_stop":
                entry = blocks.pop(ev.get("index"), None)
                if entry is None:
                    continue
                if entry["type"] != "tool_use":  # a text block's last line waits for the next output
                    continue
                lines = self._lines_for(entry, mapper)
                if not lines:
                    continue
                out = ("" if at_line_start else "\n") + "".join(line + "\n" for line in lines)
                at_line_start = True
                self.timing.mark_token()
                yielded = True
                yield out
            elif kind == "message_start":
                usage = (ev.get("message") or {}).get("usage") or {}
                self.timing.input_tokens = usage.get("input_tokens")
                self.timing.cache_read_tokens = usage.get("cache_read_input_tokens")
                self.timing.cache_write_tokens = usage.get("cache_creation_input_tokens")
            elif kind == "message_delta":
                self.timing.output_tokens = (ev.get("usage") or {}).get("output_tokens")
                delta = ev.get("delta") or {}
                stop = delta.get("stop_reason")
                if stop == "max_tokens":
                    self.timing.truncated = True
                elif stop == "refusal":
                    category = (delta.get("stop_details") or {}).get("category")
                    detail = f" ({category})" if isinstance(category, str) and category else ""
                    self.timing.mark_token()
                    yielded = True
                    yield ("" if at_line_start else "\n") + say(f"Claude declined this request{detail}") + "\n"
                    at_line_start = True
            elif kind == "error":
                raise ProviderError(f"Anthropic error: {(ev.get('error') or {}).get('type', 'unknown')}")
            elif kind == "message_stop":
                self.timing.mark_done()
                return
        raise ProviderError("Anthropic stream ended before message_stop")

    @staticmethod
    def _lines_for(entry: Mapping[str, Any], mapper: _Mapper) -> list[str]:
        name = str(entry.get("name") or "")
        if entry.get("toolset") != TOOLSET_NAME:
            return [say(f"Claude called a tool Freefall does not have: {name or 'unnamed'}")]
        raw = "".join(entry["json"]).strip()
        try:
            data = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            return [say(f"Claude sent unreadable input for {name}")]
        return mapper.lines(name, data)


def create(model: str, config: Any) -> AnthropicComputerUseProvider:
    return AnthropicComputerUseProvider(
        model=model or DEFAULT_MODEL,
        api_key=config.api_key("anthropic"),
        base_url=config.base_url("anthropic") or DEFAULT_BASE_URL,
    )
