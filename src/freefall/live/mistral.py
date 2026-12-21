"""Mistral live backend: Live mode with only a Mistral key.

Mistral has no realtime speech-to-speech API, so this backend is a cascade
that looks like a realtime session from the outside (the same events and
tools as Gemini Live or OpenAI Realtime, run by the same LiveAgent):

  mic PCM -> energy VAD -> Voxtral transcription (mistral:voxtral-small-transcribe-3-1),
                           or the speech model on this Mac the user picked
          -> chat/completions with the newest screen frame and the live tools
          -> tool calls run by the LiveAgent; results go back to the model
          -> a plain text answer becomes a `say` call, shown on screen

Spec: `mistral:<chat model>`, e.g. `mistral:mistral-5-flash` (default),
`mistral:mistral-5-nano`, `mistral:mistral-large-latest` (slower) or
`mistral:mistral-small-latest` (weaker at reading the screen).
Key: MISTRAL_API_KEY.

A turn is not a stream: the end of speech is a pause, then one transcription
and one model call per step. Transcription starts early in the pause and is
kept when the user stays quiet, so most of its time overlaps the wait.
Talking over a running turn cancels it.
"""

from __future__ import annotations

import array
import asyncio
import json
import math
import re
import sys
import time
from collections import deque
from typing import Any, AsyncIterator, Callable, Sequence

from ..audio.stt import make_stt, voice_stays_local
from ..providers._http import _safe_error_text, client
from ..providers.base import ProviderError
from ..providers.openai_compatible import delta_text
from ..types import Frame, ToolSpec
from .base import LiveEvent, Usage, resample_pcm16

# Mistral 5 Flash (a preview model, December 2026) at its lowest reasoning
# level: on the FixtureApp bench 5 of 5 runs, about 1.6 s from the end of
# speech to the first action in one model call, where mistral-large took
# 2.0 s and two calls. On fixed screens it asked which report or apps were
# meant 20 of 20 times; mistral-large quit every app without asking 3 of 10
# times when told to quit the apps not in use.
DEFAULT_MODEL = "mistral-5-flash"
# mistral-large and the Mistral 5 models think before every answer by default
# (mistral-large up to 20 s in a test). Their lowest level keeps a step near
# a second; at its default level Mistral 5 Flash once wrote its reasoning
# into a tool call. mistral-medium answers without thinking unless asked.
REASONING = {"mistral-large": "low", "mistral-5": "low"}
STT_SPEC = "mistral:voxtral-small-transcribe-3-1"  # 54 languages; audio/stt.py
RATE = 24_000

CASCADE_NOTE = """

How this session works: what the microphone picks up reaches you as a transcript, one turn at a time. The image in the newest user message is the current screen.
The microphone also hears videos, music and people talking to each other. Act or reply only when the words are a request to you about this computer. For anything else (a conversation, a video, words meant for someone else), call `ignore`: nothing is shown. Words that ask for something this computer can do (open, find, search, play, close, write) are a request, even when they are about what is on the screen.
Answer with tools, or with a short plain-text reply: it is shown to the user, so keep it to one short sentence of plain words (no markdown, lists, emoji, JSON or coordinates), in the language the user speaks. Targets are found through the app's accessibility tree: if one cannot be found, do not retry the same target; say in one sentence what you could not find.
Act on visible elements directly with `click @"description"` (no `find` first; use `find` only to learn whether something exists). Open links, buttons and list items with one click; double-click only files and icons. Open an app with `open "App name"`. Scroll with one line that names the area: `scroll @"page" 0 5` (down) or `0 -5` (up). Prefer clicking and typing into the field you clicked over keyboard shortcuts: when Freefall works in the background, shortcuts may not reach the app.
A keyboard shortcut goes to the app in front, which each message names when it is known: when the user means another app, bring it forward with `open "App name"` in the same `act` before the shortcut.
When a request leaves open what it should change and that cannot easily be undone (which apps to quit, which files or messages to delete), ask one short question naming what you see instead of choosing for the user.
Only say something is done when the newest screen shows it; if the screen did not change, say that instead."""

# Handled here, never sent to the LiveAgent: overheard speech ends the turn
# without a word on screen.
IGNORE = "ignore"
IGNORE_TOOL = {
    "type": "function",
    "function": {
        "name": IGNORE,
        "description": "The transcript is not a request to you: a video, music, people talking to each other, "
        "or words meant for someone else. Nothing happens and nothing is shown.",
        "parameters": {"type": "object", "properties": {}},
    },
}

# mistral-large (and the Mistral 5 models at their default reasoning level)
# sometimes answers with a point to click
# ({"point2d": [21, 46], "label": "quit slack"}) or writes the call out
# (act(lines=["click @\"Calculator icon in the Dock\""])) instead of calling `act`.
NOT_WORDS = (
    "That reply was data: it is neither shown to the user nor run. Call a tool to act "
    '(to click: `act` with `click @"label"`), or reply in words.'
)

AFTER_TOOLS = (
    "Screen after those tools ran. Compare it with what the user asked: if that is not visible yet, keep going "
    "or say in one sentence what is missing; reply that it is done only if this screen shows it."
)


def reasoning_effort(model: str) -> str:
    """The `reasoning_effort` a model is asked for; empty: none is sent."""
    return next((e for prefix, e in REASONING.items() if model.startswith(prefix)), "")


def rms(pcm: bytes) -> float:
    """RMS of PCM16LE over full scale (0..1), sampled every 4th sample."""
    a = array.array("h")
    a.frombytes(pcm[: len(pcm) // 2 * 2])
    s = a[::4]
    return math.sqrt(sum(x * x for x in s) / len(s)) / 32768 if s else 0.0


def log(msg: str) -> None:
    """Timings in the brain log, never what was said."""
    print(f"live(mistral): {msg}", file=sys.stderr, flush=True)


def plain(text: str) -> str:
    """Plain words for the answer: drop markdown marks the model may still add."""
    text = re.sub(r"[*_`#>]+", "", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    return re.sub(r"\s+", " ", text).strip()


def _ignored(text: str) -> bool:
    """The word on its own, not a sentence ("Ignore the popup"). The model
    may run its reasoning on after it: `ignore{} | 12:12:00 This is a ...`."""
    return re.match(rf"{IGNORE}(?:$|[^\w\s,])", plain(text).strip("\"'").lower()) is not None


def _not_words(text: str, tools: set[str]) -> bool:
    """Data written as the reply: JSON, or a tool call as text."""
    text = text.strip()
    call = re.match(r"(\w+)\s*\(", text)
    if call and call.group(1) in tools:
        return True
    if not text or text[0] not in "{[":
        return False
    try:
        json.loads(text)
    except ValueError:
        return False
    return True


def tool_args(raw: str | None) -> dict:
    """A tool call's arguments. mistral-medium sometimes ends a line on an
    escaped quote without closing the string (`click @\\"Jev result 2\\"]}`)
    and keeps writing an imagined tool result into it: cut such a line after
    its quote and drop what follows."""
    try:
        args = json.loads(raw or "{}")
    except ValueError:
        return {}
    if not isinstance(args, dict):
        return {}
    lines = args.get("lines")
    if isinstance(lines, list):
        kept = []
        for line in lines:
            if isinstance(line, str) and '"]}' in line:
                kept.append(line[: line.index('"]}') + 1])
                break
            # ... or closes it one character late: `type \\"Jev\\","`
            if isinstance(line, str):
                kept.append(line[:-1] if line.endswith('",') else line)
            elif isinstance(line, int | float) and kept and isinstance(kept[-1], str):
                # ... or splits a line's numbers off: ["scroll @\"page\"", 0, 5]
                kept[-1] += f" {line:g}"
            else:
                kept.append(line)
        args["lines"] = kept
    return args


class MistralLiveBackend:
    # Frames are only kept here (the newest goes with the next model call), so
    # a fresh one after an action costs nothing: take them as fast as they come.
    max_fps = 4.0
    audio_rate = RATE
    prefers_crops = False
    max_steps = 8  # model calls per user turn
    keep_messages = 40
    # With no decider key the session falls back to the offline 'local'
    # decider, which cannot see the screen; the live `check` tool and the
    # element chooser use fast Mistral vision instead (session.live_start).
    decider_spec = "structured:mistral:mistral-small-latest"
    early_s = 0.3  # quiet before transcribing early, while the pause runs on
    min_voiced_s = 0.25  # less is a click or a cough, not a request
    join_gap_s = 1.5  # speech this soon after a turn ended is the same request
    max_utterance_s = 15.0

    def __init__(self, model: str, config, *, silence_ms: int = 300, stt=None):
        self.model = model or DEFAULT_MODEL
        self.name = f"mistral:{self.model}"
        self._key = config.api_key("mistral")
        if not self._key:
            raise ProviderError("no Mistral API key (set MISTRAL_API_KEY)")
        self.base_url = config.base_url("mistral")
        # A speech model on this Mac, when the user picked one, keeps the
        # voice here: only its text reaches Mistral.
        self.stt = stt or make_stt(config.stt if voice_stays_local(config) else STT_SPEC, config)
        # A cascade needs a clear end of turn: a short pause inside a sentence
        # must not cut it in two.
        self.silence_s = max(silence_ms, 700) / 1000
        self.q: asyncio.Queue[LiveEvent] = asyncio.Queue()
        self.system = ""
        self.tools: list[dict] = []
        self.history: list[dict] = []
        self.frame: Frame | None = None
        self.frame_at = 0.0
        # The app keys go to, read at each model call (session.live_start
        # sets it): a still image does not always show which app is in front.
        self.front_app: Callable[[], str | None] | None = None
        self.pending: dict[str, str] = {}  # tool call id -> name, awaiting results
        self.task: asyncio.Task | None = None
        self.steps = 0
        self.said = 0
        self.step_errors: list[str] = []  # tool errors of the current step
        self.last_errors: list[str] = []  # ... and of the step before
        self.last_calls = ""  # tool calls of the previous step, to spot no-progress loops
        self.repeats = 0
        self.acted = False  # this step ran `act`: the screen may change
        # Energy VAD with a noise floor that follows steady sound (a video
        # playing, a fan), so it never counts as speech. audio.vad.EnergyVAD
        # learns its floor only from quiet audio and would stay open.
        self.floor = 0.003
        self._speaking = False
        self._quiet_s = 0.0
        self._voiced_s = 0.0
        self._speech = bytearray()
        self._pre: deque[bytes] = deque(maxlen=8)  # ~0.3 s pre-roll at 40 ms chunks
        self._early: asyncio.Task | None = None  # transcript of the speech so far
        # A request still being transcribed: (speech, voiced seconds), and
        # the seconds of audio since it ended.
        self._heard: tuple[bytes, float] | None = None
        self._since_end = 0.0

    # ------------------------------------------------------------ LiveBackend
    async def connect(self, system: str, tools: Sequence[ToolSpec]) -> None:
        self.system = system + CASCADE_NOTE
        self.tools = [
            {"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.parameters}}
            for t in tools
        ] + [IGNORE_TOOL]

    def thresholds(self) -> tuple[float, float]:
        """(start, keep) RMS levels: speech starts above `start` and keeps the
        turn open above `keep`; both sit well above the noise floor."""
        return max(0.012, self.floor * 3.0), max(0.008, self.floor * 2.0)

    async def send_audio(self, pcm: bytes, rate: int) -> None:
        pcm = resample_pcm16(pcm, rate, RATE)
        dur = len(pcm) / 2 / RATE
        level = rms(pcm)
        # The floor falls fast to quiet and rises slowly (~5 s) to steady sound.
        k = 0.2 if level < self.floor else min(1.0, dur / 5.0)
        self.floor += (level - self.floor) * k
        start, keep = self.thresholds()
        if not self._speaking:
            if level > start:
                self._speaking = True
                self._voiced_s, self._quiet_s = dur, 0.0
                self._speech = bytearray(b"".join(self._pre)) + pcm
                await self.q.put(LiveEvent("activity", active=True))
                if self._heard is not None and self._since_end <= self.join_gap_s:
                    # A pause between two sentences ended the last request,
                    # and it is still being transcribed: its words go with
                    # these as one request, never lost to a barge-in.
                    heard, voiced = self._heard
                    self._speech = bytearray(heard) + self._speech
                    self._voiced_s += voiced
                    self.cancel_turn()
                elif self.busy():  # barge-in: the user talks over a running turn
                    self.cancel_turn()
                    await self.q.put(LiveEvent("interrupted"))
            else:
                self._pre.append(pcm)
                self._since_end += dur
            return
        self._speech += pcm
        if level > keep:
            self._voiced_s += dur
            self._quiet_s = 0.0
            self._drop_early()  # speech went on: that transcript is short
        else:
            self._quiet_s += dur
            if self._early is None and self._quiet_s >= self.early_s and self._voiced_s >= self.min_voiced_s:
                self._early = asyncio.get_running_loop().create_task(self.stt.transcribe(bytes(self._speech), RATE))
        if self._quiet_s >= self.silence_s or len(self._speech) / 2 / RATE >= self.max_utterance_s:
            await self._end_utterance()

    async def send_frame(self, frame: Frame, note: str = "") -> bool:
        # Frames are not uploaded on their own: the newest one goes with the
        # next model call, so an idle Live session costs nothing.
        self.frame = frame
        self.frame_at = time.monotonic()
        return True

    async def send_text(self, text: str) -> None:
        self._start(self._user_turn(text))

    async def send_tool_result(self, call_id: str, name: str, result: dict) -> None:
        if call_id.startswith("local-") or call_id not in self.pending:
            return  # our own `say` for a text reply, or a call from a cancelled turn
        del self.pending[call_id]
        if result.get("ok") is False and result.get("error"):
            self.step_errors.append(str(result["error"]))
        self.history.append(
            {"role": "tool", "tool_call_id": call_id, "name": name, "content": json.dumps(result, default=str)[:4000]}
        )
        if self.pending:
            return
        errors, self.step_errors = sorted(self.step_errors), []
        if errors and errors == self.last_errors:
            # The same failure twice in a row: stop instead of looping to the cap.
            self.last_errors = []
            self._start(self._say(f"I could not do that: {errors[0][:120]}."))
            return
        self.last_errors = errors
        self._start(self._continue())

    async def events(self) -> AsyncIterator[LiveEvent]:
        while True:
            ev = await self.q.get()
            yield ev
            if ev.kind == "closed":
                return

    async def close(self) -> None:
        self._drop_early()
        self.cancel_turn()
        await self.q.put(LiveEvent("closed"))

    # --------------------------------------------------------------- turns
    def busy(self) -> bool:
        return bool(self.pending) or (self.task is not None and not self.task.done())

    def cancel_turn(self) -> None:
        if self.task is not None and not self.task.done():
            self.task.cancel()
        self.task = None
        # Every tool call needs an answer before the next request.
        for call_id, name in self.pending.items():
            self.history.append(
                {
                    "role": "tool",
                    "tool_call_id": call_id,
                    "name": name,
                    "content": json.dumps({"ok": False, "error": "interrupted by the user"}),
                }
            )
        self.pending.clear()

    def _drop_early(self) -> None:
        if self._early is not None:
            self._early.cancel()
            self._early = None

    def _start(self, coro) -> None:
        self.task = asyncio.get_running_loop().create_task(coro)

    async def _end_utterance(self) -> None:
        self._speaking = False
        self._quiet_s = 0.0
        await self.q.put(LiveEvent("activity", active=False))
        pcm, self._speech = bytes(self._speech), bytearray()
        early, self._early = self._early, None
        self._pre.clear()
        if self._voiced_s < self.min_voiced_s:
            if early is not None:
                early.cancel()
            return
        self._heard, self._since_end = (pcm, self._voiced_s), 0.0
        self._start(self._utterance(pcm, early))

    async def _utterance(self, pcm: bytes, early: asyncio.Task | None) -> None:
        t0 = time.monotonic()
        heard = self._heard
        try:
            # The early transcript covers all of the speech: only quiet came after it.
            text = (await early if early is not None else await self.stt.transcribe(pcm, RATE)).strip()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await self._fail(f"transcription failed: {type(exc).__name__}")
            return
        finally:
            if self._heard is heard:
                self._heard = None
        log(f"transcript {time.monotonic() - t0:.2f}s after the pause{' (early)' if early else ''}")
        if not text:
            await self.q.put(LiveEvent("turn_complete"))
            return
        await self.q.put(LiveEvent("transcript_in", text=text, final=True))
        await self._user_turn(text)

    async def _user_turn(self, text: str) -> None:
        self.steps = 0
        self.step_errors, self.last_errors = [], []
        self.last_calls, self.repeats = "", 0
        self.history.append({"role": "user", "content": self._with_screen(text)})
        await self._complete()

    async def _continue(self) -> None:
        if self.acted and self.frame is not None:
            # Look at the screen after acting: wait briefly for a newer frame
            # (frames come only when the screen changes, so none may come).
            # find and check change nothing; the model already has the screen.
            acted = time.monotonic()
            while self.frame_at < acted + 0.3 and time.monotonic() - acted < 1.5:
                await asyncio.sleep(0.1)
            self.history.append({"role": "user", "content": self._with_screen(AFTER_TOOLS)})
        await self._complete()

    def _with_screen(self, text: str) -> list[dict] | str:
        app = self.front_app() if self.front_app is not None else None
        front = f'(In front: "{app}")' if app else ""
        if self.frame is None:  # a list content is what carries a screen image
            return f"{text} {front}" if front else text
        parts = [{"type": "text", "text": text}] + ([{"type": "text", "text": front}] if front else [])
        return parts + [{"type": "image_url", "image_url": {"url": self.frame.data_url()}}]

    def _messages(self) -> list[dict]:
        """System prompt and recent history, with only the newest screen image."""
        hist = self.history[-self.keep_messages :]
        while hist and hist[0]["role"] != "user":  # never start inside a tool exchange
            hist = hist[1:]
        last_img = max((i for i, m in enumerate(hist) if isinstance(m.get("content"), list)), default=-1)
        out = [{"role": "system", "content": self.system}]
        for i, m in enumerate(hist):
            if isinstance(m.get("content"), list) and i != last_img:
                text = " ".join(p.get("text", "") for p in m["content"] if p.get("type") == "text")
                m = dict(m, content=text + " (earlier screen omitted)")
            out.append(m)
        return out

    async def _complete(self) -> None:
        if self.steps >= self.max_steps:
            await self._say("I stopped after several steps; tell me how to continue.")
            return
        self.steps += 1
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": self._messages(),
            "tools": self.tools,
            "tool_choice": "auto",
            "max_tokens": 400,
        }
        if effort := reasoning_effort(self.model):
            payload["reasoning_effort"] = effort
            payload["max_tokens"] += 1600  # thinking counts against it
        t0 = time.monotonic()
        try:
            resp = await client(self.base_url).post(
                f"{self.base_url}/chat/completions",
                headers={"authorization": f"Bearer {self._key}"},
                json=payload,
            )
        except Exception as exc:
            await self._fail(f"Mistral request failed: {type(exc).__name__}")
            return
        if resp.status_code >= 400:
            await self._fail(f"HTTP {resp.status_code} from Mistral: {_safe_error_text(resp.content, 200)}")
            return
        data = resp.json()
        usage = data.get("usage") or {}
        await self.q.put(
            LiveEvent(
                "usage",
                usage=Usage(in_text=usage.get("prompt_tokens") or 0, out_text=usage.get("completion_tokens") or 0),
            )
        )
        msg = (data.get("choices") or [{}])[0].get("message") or {}
        text = plain(delta_text(msg))
        calls = [
            (
                c.get("id", ""),
                (c.get("function") or {}).get("name", ""),
                tool_args((c.get("function") or {}).get("arguments")),
            )
            for c in msg.get("tool_calls") or []
        ]
        known = {t["function"]["name"] for t in self.tools}
        # A name that is not an identifier is the model's reasoning written
        # into the call ("{} | 13:12:00 UTC) Convo continues. No action. ...
        # ignore"), never a tool: dropped even when no real call comes with it.
        calls = [c for c in calls if c[1].isidentifier()]
        if any(n in known for _, n, _ in calls):
            # mistral-medium-latest sometimes adds a call with a junk name
            # ("asterxmlact") to a real one: it is dropped, so the model
            # never reads an "unknown tool" error for a call it did not mean.
            calls = [c for c in calls if c[1] in known]
        # Overheard, not a request: `ignore`, or the word written as the reply
        # or in `say` instead of the call. Nothing is shown and the turn ends.
        calls = [(i, IGNORE, {}) if n == "say" and _ignored(str(a.get("text", ""))) else (i, n, a) for i, n, a in calls]
        if all(n == IGNORE for _, n, _ in calls) and (calls or _ignored(text)):
            log(f"{self.model} {time.monotonic() - t0:.2f}s step {self.steps}: ignore")
            self.history.append({"role": "assistant", "content": "(not a request to me)"})
            await self.q.put(LiveEvent("turn_complete"))
            return
        calls = [c for c in calls if c[1] != IGNORE]
        if not calls and _not_words(text, known):
            log(f"{self.model} {time.monotonic() - t0:.2f}s step {self.steps}: data reply, asked again")
            self.history += [{"role": "assistant", "content": text}, {"role": "user", "content": NOT_WORDS}]
            await self._complete()
            return
        log(
            f"{self.model} {time.monotonic() - t0:.2f}s step {self.steps}: {', '.join(n for _, n, _ in calls) or 'reply'}"
        )
        entry: dict[str, Any] = {"role": "assistant", "content": text}
        if calls:
            # The arguments as run, so a repaired line is what the model sees next.
            entry["tool_calls"] = [
                {"id": i, "type": "function", "function": {"name": n, "arguments": json.dumps(a)}} for i, n, a in calls
            ]
        self.history.append(entry)
        if text:
            await self.q.put(LiveEvent("transcript_out", text=text))
        if not calls:
            if text:
                await self._say(text, record=False)
            else:
                await self.q.put(LiveEvent("turn_complete"))
            return
        sig = json.dumps([(n, a) for _, n, a in calls])
        self.repeats = self.repeats + 1 if sig == self.last_calls else 0
        self.last_calls = sig
        if self.repeats >= 2:
            # The same tools with the same arguments a third time in a row: they
            # report success but the screen does not change. Stop and say so.
            self.history[-1] = {"role": "assistant", "content": text}
            await self._say("That did not change anything on the screen, so I stopped.")
            return
        self.acted = any(n == "act" for _, n, _ in calls)
        for call_id, name, _ in calls:
            self.pending[call_id] = name
        for call_id, name, args in calls:
            await self.q.put(LiveEvent("tool_call", call_id=call_id, name=name, args=args))

    async def _say(self, text: str, record: bool = True) -> None:
        """Show a reply through the `say` tool and end the turn."""
        if record:
            self.history.append({"role": "assistant", "content": text})
        self.said += 1
        await self.q.put(LiveEvent("tool_call", call_id=f"local-{self.said}", name="say", args={"text": text}))
        await self.q.put(LiveEvent("turn_complete"))

    async def _fail(self, why: str) -> None:
        log(f"error: {why[:200]}")
        await self.q.put(LiveEvent("error", text=why[:200]))
        await self._say("Sorry, Mistral did not answer. Try again.", record=False)


def create(model: str, config, silence_ms: int = 300, **kw) -> MistralLiveBackend:
    return MistralLiveBackend(model or DEFAULT_MODEL, config, silence_ms=silence_ms, **kw)
