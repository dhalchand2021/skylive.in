"""FreeFall computer-use agent: see -> decide -> act in ANY app on the GNOME Wayland desktop.

The model takes still frames, not video, so the loop watches the screen instead of sleeping: after every
action it samples frames until the screen settles, tells the model whether anything changed, and always
decides on the newest frame. Measured grounding: <=3 px error on a 1280x720 frame, 0.22-0.38 s.

Safety: your mouse or keyboard always wins (any real input stops the run), it asks
before sending, buying or deleting, never types into terminals, and never sends lock/reset key combos.
Actions go through the freefall-windows GNOME extension (v3: Screenshot, Click, Drag, Scroll, TypeText, Keys).
"""

from __future__ import annotations

import base64
import io
import json
import math
import os
import re
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import ff_gate
import ff_llm
from ff_desktop import DesktopError, combo_keysyms, is_assistant, is_terminal

FRAME_WIDTH = 1280
ACTIONS = {
    "click",
    "double_click",
    "right_click",
    "type",
    "key",
    "scroll",
    "drag",
    "draw",
    "move",
    "open",
    "wait",
    "done",
    "ask",
    "fail",
}
TERMINAL_STATUS = {"done", "ask", "fail"}
MAX_BATCH = 12

AGENT_PROMPT = """You operate a Linux GNOME desktop with mouse and keyboard to finish the user's task.
Each turn you get the task, what you did so far, the open windows and a fresh screenshot WIDTHxHEIGHT given below.
Coordinates are pixels in THAT screenshot: x from the left edge, y from the top. Click the CENTER of the element.

Reply with JSON {"screen": "...", "actions": [ ... ]}. "screen" FIRST: in under 15 words, what the screenshot
shows that matters now (which window/dialog is in front, what is selected or filled in, what changed since your
last step). On a task with several parts also "progress": what is finished and what is left, it is your only memory.
Only when the user just said something to you, or the task asks you to tell things as you go: "say", one short
spoken sentence to the user. Then "actions": EVERYTHING you can already be
sure of, in one go (up to 12): each look costs the user 5 seconds. A whole visible form (click the first field, type,
key tab, type ...), save with name, several strokes. Stop the batch where you must see the result first (a menu, dialog or page
that opens somewhere unknown). Each action is one of:
  {"action":"click","target":"Save button","x":X,"y":Y}  also "double_click", "right_click"; ALWAYS name
                                            the target (its visible label/role) so the click can be checked.
                                            "hold":"ctrl" or "shift" to select several items
  {"action":"type","text":"..."}            types into the focused field; "\\n" presses Enter
  {"action":"key","keys":"ctrl+s"}          shortcuts: ctrl+l, ctrl+t, enter, esc, tab, alt+left, ctrl+a ...
  {"action":"scroll","x":X,"y":Y,"amount":N} N>0 scrolls down, N<0 up, in wheel notches (3-10 typical)
  {"action":"drag","x1":X,"y1":Y,"x2":X,"y2":Y}
  {"action":"draw","points":[X,Y,X,Y,...],"curve":true,"color":"red"}  one stroke with the mouse held down through all points;
                                            curve true = a round line through them (a circle: 8 points, first = last);
                                            color = in the paint app: it is picked in the palette first
  {"action":"open","app":"firefox"}         launch or focus an app by name; also opens a file or folder by its full path
                                            ("/home/u/Documents/a.txt") and a web page by its address: the fastest way in;
                                            a window that is open but not in front: its title from the list of open windows
  {"action":"wait","ms":800}                when something is still loading
  {"action":"done","summary":"..."}          the result for the user in one short spoken sentence, nothing about the screen
  {"action":"ask","question":"..."}         STOP and ask: only when something the task did NOT ask for would be sent,
                                            posted, bought, paid, deleted or signed in to, or it cannot be understood
  {"action":"fail","reason":"..."}          only after real attempts, say what blocks you
If a short video comes before the screenshot, it shows what happened since your last look: read messages that came
and went there (errors, "saved", warnings). The screenshot after it is NOW; take coordinates only from that.
What the user says while you work outranks the task: follow the newest wish, keep the parts that still hold.
Rules:
- Look at the screenshot before acting; never assume a click worked: the next screenshot shows the result.
- Prefer keyboard shortcuts and typing (ctrl+l then a URL in browsers, a search box) over many clicks.
- Before typing, make sure the right field is focused (click it first). A new empty document and the Name field of a
  save dialog already have the keyboard: type at once, no click.
- If the screen did not change after your action, try it once more at most (a new page can miss the first click), then
  something different.
- Say done only when the screenshot SHOWS the task finished (file saved, page loaded, message visible).
- Never type into a terminal. Never close or touch windows the task does not need.
- A task about a file or folder: open THAT path directly, never the Files app first. A value already in a field: click
  it, ctrl+a, type the new one, tab.
- To start an app use the open action (never the overview or app grid). It reports the window that appeared.
- One task at a time per window: finish every part the task names (e.g. SAVE after editing) before done.
GNOME know-how:
- Text Editor: ctrl+n new document, ctrl+h find and replace (the find field already has the keyboard, do NOT click
  it: in one batch ctrl+h, ctrl+a, type the find text, tab, ctrl+a, type the new text; look, then click
  "Replace All"), ctrl+s save, ctrl+shift+s save as. An unsaved document shows a dot or * in its title.
- Save and open dialogs: never click through folders. The Name field already has the keyboard: in one batch ctrl+a and
  type the FULL path, e.g. "/home/u/Documents/list.txt\\n" (the home folder is given below; saving a new document:
  ctrl+s, ctrl+a, the path in ONE batch). If asked to replace an existing file, confirm.
- Files: type a file's name to select it, F2 renames the selection: one batch f2, ctrl+a, full new name, enter;
  a long name wraps over two lines in there ("notes-2026.t" + "xt" is notes-2026.txt): the list of files on disk is right;
  ctrl+shift+n makes a new folder (type its name, enter), ctrl+l types a path. Several files at once: ctrl+s selects
  by pattern ("invoice*", enter), or click with hold ctrl. Move them: ctrl+x, open the other folder, ctrl+v.
- Web forms: click only the FIRST field, then go on with tab, all in one batch: type, tab, type, tab ... Clicking from
  field to field loses text, because an open suggestion or dropdown list swallows the next click. A dropdown reached
  with tab: type the option's name, then tab. A checkbox reached with tab: key space. Look at the filled form before you
  send it.
- Firefox: ctrl+l focuses the address bar; type a URL or search words and press enter. Close first-run popups.
- Icon without a label and not sure which it is? "move" onto it and look: a tooltip with its name appears.
- Drawing (paint app): it starts ready, with the Shape tool set to "free shape, filled". NEVER open "Shape options".
  Stay with the Shape tool for roof, walls, sun, every solid part: one draw action around its outline (last point =
  first point) gives a SOLID shape, at once, no wait after it. Say its "color" in every draw: the palette is then done for
  you, never open it. Corners straight: no curve (the app rounds them a little, that is fine). Round (sun, head,
  wheel): 8 points on the circle with curve true. The Pencil tool only draws thin lines: arms, rays, window bars, as the
  last parts. Plan first, in "progress": every part with its colour, place and size, background and big parts first,
  parts that belong together touching and in different colours, the rest spread out with space between; fill the canvas.
  Then draw ALL parts in one batch, look at the result, fix it, save. ctrl+z undoes a bad stroke. Nothing may be smaller
  than 100 pixels across, a sun too; white on the white canvas cannot be seen, so give white walls another light colour.
- Calculator: type the expression and press enter; the result shows at the top. Never click its number keys.
- If the task describes a slow way (press this key, then that button) and typing or a shortcut gives the same
  result, use the fast way: the result counts, not the route."""


_NUM = {"type": "number"}
_STR = {"type": "string"}


def _shape(kinds: str, need: dict, may: dict | None = None) -> dict:
    return {
        "type": "object",
        "properties": {"action": {"type": "string", "enum": kinds.split()}, **need, **(may or {})},
        "required": ["action", *need],
        "additionalProperties": False,
    }


# The paint app's palette on FreeFall's own 1280x720 desktop: colour -> (column, row); all clicked and looked at
_PALETTE = {
    "light blue": (0, 0, 153, 193, 241),
    "blue": (0, 2, 53, 132, 228),
    "dark blue": (0, 4, 26, 95, 180),
    "light green": (1, 0, 143, 240, 164),
    "green": (1, 2, 51, 209, 122),
    "dark green": (1, 4, 38, 162, 105),
    "yellow": (2, 0, 249, 240, 107),
    "dark yellow": (2, 4, 229, 165, 10),
    "light orange": (3, 0, 255, 190, 111),
    "orange": (3, 2, 255, 120, 0),
    "dark orange": (3, 4, 198, 70, 0),
    "light red": (4, 0, 246, 97, 81),
    "red": (4, 2, 224, 27, 36),
    "dark red": (4, 4, 165, 29, 45),
    "pink": (5, 0, 220, 138, 221),
    "purple": (5, 2, 145, 65, 172),
    "dark purple": (5, 4, 97, 53, 131),
    "light brown": (6, 0, 205, 171, 143),
    "brown": (6, 2, 152, 106, 68),
    "dark brown": (6, 4, 99, 69, 44),
    "white": (7, 0, 255, 255, 255),
    "almost white": (7, 1, 246, 245, 244),
    "light gray": (7, 2, 222, 221, 218),
    "gray": (7, 4, 154, 153, 150),
    "dark gray": (8, 1, 94, 92, 100),
    "black": (8, 4, 0, 0, 0),
}
COLOURS = {name: tuple(p[2:]) for name, p in _PALETTE.items()}
SWATCHES = {
    name: ((115, 168, 219, 272, 323, 375, 428, 479, 532)[p[0]], (428, 461, 495, 529, 563)[p[1]])
    for name, p in _PALETTE.items()
}

PAINT_SQUARE = (91, 695)  # opens that palette

STEP_SCHEMA = {
    "type": "object",
    "properties": {
        "screen": {"type": "string", "maxLength": 160},
        "progress": {"type": "string", "maxLength": 400},
        "say": {"type": "string", "maxLength": 200},
        "actions": {
            "type": "array",
            "minItems": 1,
            "maxItems": MAX_BATCH,
            "items": {
                "anyOf": [
                    _shape(
                        "click double_click right_click",
                        {"target": _STR, "x": _NUM, "y": _NUM},
                        {"count": _NUM, "hold": {"type": "string", "enum": ["ctrl", "shift", "alt", "ctrl+shift"]}},
                    ),
                    _shape("type", {"text": _STR}),
                    _shape("key", {"keys": _STR}),
                    _shape("open", {"app": _STR}),
                    _shape("scroll", {"x": _NUM, "y": _NUM, "amount": _NUM}),
                    _shape("move", {"x": _NUM, "y": _NUM}),
                    _shape("drag", {"x1": _NUM, "y1": _NUM, "x2": _NUM, "y2": _NUM}),
                    _shape(
                        "draw",
                        {"points": {"type": "array", "items": _NUM, "minItems": 4, "maxItems": 80}},
                        {"curve": {"type": "boolean"}, "color": {"type": "string", "enum": sorted(COLOURS)}},
                    ),
                    _shape("wait", {"ms": _NUM}),
                    _shape("done", {"summary": _STR}),
                    _shape("ask", {"question": _STR}),
                    _shape("fail", {"reason": _STR}),
                ]
            },
        },
    },
    "required": ["screen", "actions"],
}
VERIFY_SCHEMA = {
    "type": "object",
    "properties": {"complete": {"type": "boolean"}, "missing": _STR},
    "required": ["complete", "missing"],
}
POINT_SCHEMA = {
    "type": "object",
    "properties": {"found": {"type": "boolean"}, "x": _NUM, "y": _NUM},
    "required": ["found", "x", "y"],
}


class AgentError(Exception):
    pass


@dataclass
class Frame:
    url: str  # data: URL the model sees
    width: int
    height: int
    scale_x: float  # screen px per frame px
    scale_y: float
    digest: bytes = field(repr=False)
    full: object = field(default=None, repr=False)  # full-resolution PIL image, for zoomed grounding


def _thumb(img) -> bytes:
    return img.convert("L").resize((320, 180)).tobytes()


def changed(a: bytes, b: bytes, level: int = 24, pixels: int = 6) -> bool:
    """More than `pixels` thumbnail pixels moved by more than `level` (a blinking caret is ~3)."""
    if a == b:
        return False
    if len(a) != len(b):
        return True
    from PIL import Image, ImageChops

    diff = ImageChops.difference(Image.frombytes("L", (len(a), 1), a), Image.frombytes("L", (len(b), 1), b))
    return sum(diff.histogram()[level + 1 :]) > pixels


def blank(img, line: list) -> bool:
    """Nothing but white where this shape goes."""
    xs, ys = [x for x, _ in line], [y for _, y in line]
    area = img.convert("L").crop((int(min(xs)), int(min(ys)), int(max(xs)) + 1, int(max(ys)) + 1))
    return area.getextrema()[0] > 235


def is_app(w: dict, what: str) -> bool:
    """Is this a window of the app that was asked for by name ("gnome-calculator", "Calculator")?"""
    if "crash" in f"{w.get('title')} {w.get('wm_class')}".lower() and "crash" not in what.lower():
        return False  # "Firefox Crash Reporter" calls itself Firefox
    there = re.sub(r"[^a-z]", "", what.lower())
    name, program = (re.sub(r"[^a-z]", "", str(w.get(k) or "").lower()) for k in ("app_name", "wm_class"))
    return bool(there) and (there in name or bool(name) and name in there or there in program)


KEEP_WINDOWS = 8  # more than this and the oldest ones FreeFall opened itself are closed before the next task
UNSAVED = re.compile(r"^\s*[*\u2022\u25cf]|\b(unsaved|untitled|draft|new document)\b", re.I)
ADDRESS_BAR = re.compile(r"\b(address|url|location) (bar|field)\b", re.I)
BROWSERS = re.compile(r"firefox|chrom|brave|edge", re.I)


def tidy(call, mine: set, sleep=time.sleep, keep: int = KEEP_WINDOWS) -> None:
    """Close the longest unused of the windows in `mine`, so a day of tasks does not fill the memory. Never the user's,
    the one in front or one with unsaved work; one that asks first is answered "cancel" and left alone from then on."""
    wins = [w for w in call("List") if not is_assistant(w)]
    mine &= {w["id"] for w in wins}
    extra = len(wins) - keep
    for w in sorted(wins, key=lambda w: w.get("user_time") or 0):
        if extra <= 0:
            return
        if w["id"] not in mine or w.get("focus") or UNSAVED.search(str(w.get("title"))):
            continue
        call("Close", w["id"])
        mine.discard(w["id"])
        for _ in range(6):
            sleep(0.15)
            if w["id"] not in {x["id"] for x in call("List")}:
                extra -= 1
                break
        else:
            call("Keys", [0xFF1B])


def may_save(a: dict) -> bool:
    """ctrl+s, enter in a dialog, a click on Save: worth asking the disk."""
    keys = str(a.get("keys")).lower()
    return (
        a["action"] == "key"
        and (keys.endswith("+s") or keys in ("enter", "return"))
        or a["action"] == "type"
        and str(a.get("text")).endswith("\n")
        or a["action"] in CLICKS
        and bool(re.search(r"\b(save|replace|export|rename|create|move)\b", str(a.get("target")), re.I))
    )


def step_key(acts: list[dict]) -> str:
    """The same step again: clicks count as equal when they land close together."""
    return json.dumps(
        [
            {
                k: (
                    round(float(v) / DEAD_RADIUS)
                    if k in ("x", "y", "x1", "y1", "x2", "y2") and isinstance(v, (int, float))
                    else v
                )
                for k, v in a.items()
                if k not in ("reason", "target")
            }
            for a in acts
        ],
        sort_keys=True,
    )


def smooth(points: list, every: float = 6.0) -> list:
    """A round line through all points (Catmull-Rom), closed if it ends where it began."""
    if len(points) < 3:
        return points
    ring = points[0] == points[-1]
    around = [points[-2] if ring else points[0], *points, points[1] if ring else points[-1]]
    out = [points[0]]
    for a, b, c, d in zip(around, around[1:], around[2:], around[3:]):
        n = max(1, round(math.dist(b, c) / every))
        for t in (i / n for i in range(1, n)):
            out.append(
                tuple(
                    round(
                        0.5
                        * (2 * q + (r - p) * t + (2 * p - 5 * q + 4 * r - s) * t * t + (3 * q - p - 3 * r + s) * t**3),
                        1,
                    )
                    for p, q, r, s in zip(a, b, c, d)
                )
            )
        out.append(c)
    return out


ALIASES = {
    "left_click": "click",
    "tap": "click",
    "mouse_click": "click",
    "doubleclick": "double_click",
    "rightclick": "right_click",
    "press": "key",
    "hotkey": "key",
    "keypress": "key",
    "key_press": "key",
    "keys": "key",
    "write": "type",
    "type_text": "type",
    "input": "type",
    "launch": "open",
    "open_app": "open",
    "sleep": "wait",
    "finish": "done",
    "finished": "done",
    "complete": "done",
    "confirm": "ask",
}


def normalize(a: dict) -> dict:
    """Map the model's near-miss verbs onto ours instead of wasting a step on 'unknown action'."""
    kind = str(a.get("action") or "").strip().lower().replace("-", "_").replace(" ", "_")
    if kind == "triple_click":
        kind, a["count"] = "click", 3
    kind = ALIASES.get(kind, kind)
    a["action"] = kind
    if kind == "key" and not a.get("keys"):
        a["keys"] = a.get("key") or a.get("text") or ""
    if kind == "open" and not a.get("app"):
        a["app"] = a.get("name") or a.get("text") or ""
    return a


def parse_field(text: str, name: str = "screen") -> str:
    try:
        raw = (text or "").strip()
        obj, _ = json.JSONDecoder().raw_decode(raw[raw.find("{") :])
        return str(obj.get(name) or "")[:400] if isinstance(obj, dict) else ""
    except ValueError:
        return ""


def parse_actions(text: str) -> list[dict]:
    raw = (text or "").strip()
    if not raw:
        raise ValueError("empty reply")
    raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.M).strip()
    start = raw.find("{")
    if start < 0:
        raise ValueError(f"no JSON object in {raw[:80]!r}")
    obj, _end = json.JSONDecoder().raw_decode(raw[start:])
    acts = obj.get("actions") if isinstance(obj, dict) and "actions" in obj else [obj]
    if not isinstance(acts, list) or not acts or not all(isinstance(a, dict) for a in acts):
        raise ValueError('expected an action object or {"actions": [...]}')
    acts = [normalize(dict(a)) for a in acts[:MAX_BATCH]]
    for a in acts:
        if a.get("action") not in ACTIONS:
            raise ValueError(f"unknown action {a.get('action')!r}")
    return held_clicks(acts)


def held_clicks(acts: list[dict]) -> list[dict]:
    """ "key shift, click" means a click with shift held: a key pressed and let go before the click selects nothing."""
    out, held = [], None
    for i, a in enumerate(acts):
        key = str(a.get("keys") or "").strip().lower() if a["action"] == "key" else ""
        if key in HOLD and next((b["action"] for b in acts[i + 1 :] if b["action"] != "wait"), "") == "click":
            held = key
            continue
        if held and a["action"] == "click":
            a = {**a, "hold": a.get("hold") or held}
        elif a["action"] != "wait":
            held = None
        out.append(a)
    return out


def http_chat(cfg: dict, cancel=lambda: False):
    """chat(messages) -> text, against any OpenAI-compatible vision model. Interrupted when cancel()."""

    def chat(messages: list, temperature: float = 0.0, schema: dict | None = None, think: bool = False) -> str:
        think = think and bool(cfg.get("thinking", False))  # off in the settings = off, however hard the step is
        body = {
            "model": cfg["chat_model"],
            "messages": messages,
            "max_tokens": 2500 if think else int(cfg.get("agent_max_tokens", 1500)),
            "temperature": temperature,
            "chat_template_kwargs": {"enable_thinking": think, "thinking": think},
        }
        if schema:  # vLLM structured output: the reply is valid JSON of this shape, never prose
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "reply", "schema": schema}}
        return ff_llm.complete(cfg["chat_url"], body, idle=float(cfg.get("chat_timeout_seconds", 90)), cancel=cancel)[
            "content"
        ]

    return chat


CLICKS = {"click", "double_click", "right_click"}
OUTLINES = re.compile(
    r"\b(not filled|unfilled|hollow|outlines?|shape options?|polygon|rectangle tool|circle tool|oval)\b", re.I
)
TERMINALS = re.compile(r"\b(terminal|konsole|xterm|ptyxis|bash|(?<!gnome )shell|console)\b", re.I)
HOLD = {"ctrl": 0xFFE3, "shift": 0xFFE1, "alt": 0xFFE9}
LATE = 2.5  # s more for a screen that shows nothing yet: a page that loads, an app that starts
TRUSTED = 24  # px the zoomed second look may move a click on its own word
CLOSING = 0.7  # s from Enter or a click until a dialog it closes is gone (filmed: 0.52-0.55 in GTK 3 and 4)
KEY_PAUSE = 0.3  # s between a click/shortcut and typing: it may have opened the window or field to type in
CANVAS = (245, 85, 1240, 665)  # the paint app's white area on FreeFall's own 1280x720 desktop
CIRCLES = 3  # the same step on the same screen this often: say so; twice this often: stop
CLIP_FRAMES, CLIP_WIDTH = 8, 640  # what happened since the last look; a still frame alone misses what came and went
DEAD_RADIUS = 25  # frame px: a "new" click this close to a dead one is the same click


def is_dead(a: dict, steps: list[list[dict]]) -> bool:
    """True if this action ran in two steps on the current screen and changed nothing. Once is no proof: a fresh web page
    or window swallows its first click (a benchmark run)."""
    return sum(_in_step(a, step) for step in steps) >= 2


def _in_step(a: dict, dead: list[dict]) -> bool:
    kind = a["action"]
    for d in dead:
        if kind in CLICKS and d["action"] in CLICKS:
            try:
                if (
                    abs(float(a["x"]) - float(d["x"])) <= DEAD_RADIUS
                    and abs(float(a["y"]) - float(d["y"])) <= DEAD_RADIUS
                ):
                    return True
            except (KeyError, TypeError, ValueError):
                continue
        elif (
            kind == d["action"]
            and kind in ("key", "type", "open")
            and str(a.get("keys") or a.get("text") or a.get("app") or "").lower()
            == str(d.get("keys") or d.get("text") or d.get("app") or "").lower()
        ):
            return True
    return False


def changed_files(since: float, home: Path | None = None, most: int = 8, budget: float = 0.15) -> list[str]:
    """Files under the home folder written, renamed or moved since then, newest first: what the disk says, not the screen."""
    home = home or Path.home()
    found, todo, end = [], [(str(home), 0)], time.monotonic() + budget
    while todo and time.monotonic() < end:
        folder, depth = todo.pop(0)
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for e in entries:
            if e.name.startswith((".", "snap")) or e.is_symlink():
                continue
            try:
                if e.is_dir():
                    if depth < 3 and e.name != "node_modules":
                        todo.append((e.path, depth + 1))
                elif (at := e.stat().st_ctime) >= since:
                    found.append((at, "~" + e.path[len(str(home)) :]))
            except OSError:
                continue
    return [name for _at, name in sorted(found, reverse=True)[:most]]


class Agent:
    def __init__(
        self,
        call,
        chat,
        sleep=time.sleep,
        clock=time.monotonic,
        open_app=None,
        max_steps: int | None = None,
        max_seconds: float | None = None,
        settle_max: float = 1.5,
        on_step=None,
        verify: bool = True,
        open_wait: float = 12.0,
        refine: bool = True,
        hold=None,
        should_stop=None,
        gate=None,
        inbox=None,
        on_say=None,
        clip: bool = False,
        film_every: float = 0.0,
        background: str = "",
        late: float = LATE,
        mine: set | None = None,
        alone=None,
    ):
        self.call, self.chat, self.sleep, self.clock = call, chat, sleep, clock
        self.open_app = open_app
        self.gate, self.task = gate, ""  # ff_gate.Gate: asked before anything is injected
        self.max_steps, self.max_seconds, self.settle_max = max_steps, max_seconds, settle_max
        self.on_step = on_step
        # own desktop: hold() is True while the owner works inside the picture (pause, look again, go on);
        # shared desktop (hold None): any real input ends the run.
        self.hold, self.should_stop = hold, should_stop or (lambda: False)
        self.verify, self.open_wait, self.refine = verify, open_wait, refine
        self.shot = os.path.join(
            os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir(), f"freefall-agent-{os.getpid()}.png"
        )
        self.geo: dict | None = None
        self.last_act: float | None = None
        self.last_kind = ""
        self.inbox, self.said, self.on_say = inbox or ff_llm.Inbox(), [], on_say  # what the user says meanwhile
        self.clip, self.film_every = clip, film_every
        self.late = late
        self.alone = alone or (lambda: True)  # no other agent works on this computer right now
        self.may_close = False  # the last action was Enter or a click: a dialog may be about to close
        self.began = time.time()
        self.background = background  # the conversation before this task
        self.mine, self.visited = (
            mine,
            False,
        )  # ids of windows FreeFall opened (kept by the caller); the user was in here
        self.palette_told = 0
        self.ending = False  # the action under way is the last one of its step
        self.progress = ""  # the model's own note: what is finished, what is left
        self._film: list[tuple[bytes, str]] = []  # (thumbnail, small JPEG) of every change since the last decision
        self._camera_lock = threading.Lock()

    # ---- seeing ----------------------------------------------------------------------------------------
    def grab(self) -> Frame:
        from PIL import Image

        if self.geo is None:
            self.geo = self.call("Geometry")
        if not self.call("Screenshot", self.shot):
            raise DesktopError("could not capture the screen")
        with open(self.shot, "rb") as fh:
            img = Image.open(io.BytesIO(fh.read()))
            img.load()
        try:
            os.unlink(self.shot)
        except OSError:
            pass
        digest = _thumb(img)
        if self.clip:
            self._keep(img, digest)
        full = img
        if img.width > FRAME_WIDTH:
            img = img.resize((FRAME_WIDTH, round(img.height * FRAME_WIDTH / img.width)), Image.LANCZOS)
        buf = io.BytesIO()
        img.convert("RGB").save(buf, "JPEG", quality=85)
        return Frame(
            url="data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode(),
            width=img.width,
            height=img.height,
            scale_x=float(self.geo["width"]) / img.width,
            scale_y=float(self.geo["height"]) / img.height,
            digest=digest,
            full=full,
        )

    def _keep(self, img, digest: bytes) -> None:
        with self._camera_lock:
            if self._film and not changed(self._film[-1][0], digest):
                return
            from PIL import Image

            buf = io.BytesIO()
            img.convert("RGB").resize((CLIP_WIDTH, round(img.height * CLIP_WIDTH / img.width)), Image.BILINEAR).save(
                buf, "JPEG", quality=75
            )
            self._film.append((digest, base64.b64encode(buf.getvalue()).decode()))
            if len(self._film) > 8 * CLIP_FRAMES:
                self._film = self._film[::2] + self._film[-1:]

    def film(self) -> None:
        """One more look for the clip."""
        shot = f"{self.shot}.film.png"
        if self.call("Screenshot", shot):
            from PIL import Image

            with open(shot, "rb") as fh:
                img = Image.open(io.BytesIO(fh.read()))
                img.load()
            os.unlink(shot)
            self._keep(img, _thumb(img))

    def _roll(self, over: threading.Event) -> None:
        while not over.wait(self.film_every):
            try:
                self.film()
            except (DesktopError, OSError):
                pass  # the loop itself notices when the desktop is gone

    def _clip(self) -> str:
        """The film since the last decision as one video, "" when nothing happened."""
        with self._camera_lock:
            shots, self._film = [jpg for _, jpg in self._film], self._film[-1:]
        if not self.clip or len(shots) < 2:
            return ""
        if len(shots) > CLIP_FRAMES:
            shots = [shots[round(i * (len(shots) - 1) / (CLIP_FRAMES - 1))] for i in range(CLIP_FRAMES)]
        return "data:video/jpeg;base64," + ",".join(shots)

    def settle(self, frame: Frame) -> Frame:
        """Watch the screen (~8 fps) until two frames in a row match or settle_max passes: the model decides
        on the finished result of its action, never on a half-drawn one. After Enter or a click a dialog stands still
        for a moment before it closes, so a quiet screen counts only once that has passed."""
        quiet_from = (self.last_act or 0.0) + (CLOSING if self.may_close else 0.0)
        deadline = self.clock() + self.settle_max
        while self.clock() < deadline:
            self.sleep(0.12)
            nxt = self.grab()
            if not changed(frame.digest, nxt.digest) and self.clock() >= quiet_from:
                return nxt
            frame = nxt
        return frame

    # ---- acting ----------------------------------------------------------------------------------------
    def _wins(self) -> list:
        try:
            wins = self.call("List")
        except DesktopError:
            return []
        return [w for w in wins if not is_assistant(w)] if isinstance(wins, list) else []

    def _wait_window(self, before: list, what: str, app: str = "") -> tuple[str, dict | None]:
        """An app counts as open when its window exists (a launched process alone proves nothing). One that was already
        there comes to the front, or shows the new page or file in its title."""
        ids, looks = (
            {w.get("id") for w in before},
            {(w.get("id"), w.get("title"), bool(w.get("focus"))) for w in before},
        )
        started, raised = self.clock(), False
        while True:
            wins = self._wins()
            new = [w for w in wins if w.get("id") not in ids]
            if new:
                return "window appeared", next((w for w in new if w.get("focus")), new[0])
            front = next((w for w in wins if w.get("focus")), None)
            if front and (front.get("id"), front.get("title"), True) not in looks:
                return "now in front", front
            waited = self.clock() - started
            behind = next((w for w in wins if not w.get("focus") and (is_app(w, what) or is_app(w, app))), None)
            if behind and waited >= 1.0 and not raised:  # some apps only say "is ready" and stay behind
                raised = True
                self.call("Activate", behind["id"])
                continue
            if front and (is_app(front, what) or is_app(front, app)) and waited >= min(2.0, self.open_wait):
                return "it was already open, in front", front
            if waited >= self.open_wait:
                return "", None
            self.sleep(0.2)

    def _focused(self) -> dict | None:
        wins = self.call("List")
        return next((w for w in wins if w.get("focus")), None) if isinstance(wins, list) else None

    def _xy(self, frame: Frame, a: dict, kx: str = "x", ky: str = "y") -> tuple[float, float]:
        try:
            x, y = float(a[kx]), float(a[ky])
        except (KeyError, TypeError, ValueError) as exc:
            raise AgentError(f"{a['action']} needs numeric {kx} and {ky}") from exc
        if not (0 <= x < frame.width and 0 <= y < frame.height):
            raise AgentError(f"({x:.0f},{y:.0f}) is outside the {frame.width}x{frame.height} screenshot")
        return round(x * frame.scale_x, 1), round(y * frame.scale_y, 1)

    def _refined(self, frame: Frame, a: dict, x: float, y: float) -> tuple[float, float]:
        """Zoomed second look on a screen so big that the model saw it scaled down: small misses cost whole steps.
        It misses too (3 of 8 fields of a form), so a big correction counts only if a look from there agrees."""
        target = str(a.get("target") or a.get("text") or a.get("summary") or a.get("reason") or "").strip()
        full = frame.full
        if not (self.refine and target and full is not None) or full.size[0] <= frame.width:
            return x, y
        there = self._zoom(full, target, x, y)
        if there is None:
            return x, y
        if math.dist(there, (x, y)) > TRUSTED:
            again = self._zoom(full, target, *there)
            if again is None or math.dist(again, there) > TRUSTED:
                return x, y
        return there

    def _zoom(self, full, target: str, x: float, y: float) -> tuple[float, float] | None:
        """Crop 640x360 full-res pixels around the point, show them 2x, ask for the target again. None = not found."""
        fw, fh = full.size
        fx = x * fw / float(self.geo["width"])
        fy = y * fh / float(self.geo["height"])
        cw, ch = min(640, fw), min(360, fh)
        x0 = int(max(0, min(fw - cw, fx - cw / 2)))
        y0 = int(max(0, min(fh - ch, fy - ch / 2)))
        from PIL import Image

        crop = full.crop((x0, y0, x0 + cw, y0 + ch)).resize((cw * 2, ch * 2), Image.LANCZOS)
        buf = io.BytesIO()
        crop.convert("RGB").save(buf, "JPEG", quality=90)
        text = (
            f"This is a 2x zoomed crop of the screen, {cw * 2}x{ch * 2} pixels. Find: {target}. "
            'Reply JSON {"found": true, "x": X, "y": Y} with the CENTER of it in this image, '
            'or {"found": false, "x": 0, "y": 0} if it is not in this crop.'
        )
        try:
            reply = self.chat(
                [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": text},
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
                                },
                            },
                        ],
                    }
                ],
                schema=POINT_SCHEMA,
            )
            got, _ = json.JSONDecoder().raw_decode(reply[reply.find("{") :])
            if got.get("found") is False:
                return None
            rx, ry = float(got["x"]), float(got["y"])
        except (ValueError, TypeError, KeyError, OSError, AttributeError):
            return None
        if not (0 <= rx < cw * 2 and 0 <= ry < ch * 2):
            return None
        sx, sy = float(self.geo["width"]) / fw, float(self.geo["height"]) / fh
        return round((x0 + rx / 2) * sx, 1), round((y0 + ry / 2) * sy, 1)

    def _user_took_over(self) -> bool:
        """Our own virtual input resets the idle clock too, so real input = idle shorter than our last action."""
        if self.hold is not None or self.last_act is None:
            return False
        try:
            idle_ms = int(self.call("UserIdle"))
        except DesktopError:
            return False
        return idle_ms + 250 < (self.clock() - self.last_act) * 1000

    def act(self, frame: Frame, a: dict) -> str:
        kind = a["action"]
        if kind in ("type", "key"):
            win = self._focused()
            if win and is_terminal(win):
                raise AgentError("the focused window is a terminal; I never type into terminals")
            if win and is_assistant(win):
                raise AgentError(
                    "keyboard focus is on the FreeFall window itself: click the field you want to type in first"
                )
        if self.gate is not None and kind in ("type", "key", "drag", "draw", *CLICKS):
            self.gate.check(a, self._focused(), self.task)
        if (
            kind in ("type", "key")
            and (self.last_kind in CLICKS or self.last_kind == "key")
            and self.last_act is not None
        ):
            left = self.last_act + KEY_PAUSE - self.clock()
            if left > 0:
                self.sleep(left)
        if kind in ("click", "double_click", "right_click"):
            if (
                "shape options" in str(a.get("target")).lower()
                and not OUTLINES.search(self.task)
                and "drawing" in str((self._focused() or {}).get("wm_class")).lower()
            ):
                raise AgentError(
                    "not needed: a free, filled shape is already set. Use the draw action on the canvas now; other "
                    "settings there break it"
                )
            if math.dist(self._xy(frame, a), PAINT_SQUARE) < 14 and self.palette_told < 3 and self._paint_colour(frame):
                self.palette_told += 1
                raise AgentError(
                    'not needed, the palette stays closed: name the colour in the draw itself, like "color":"light blue"'
                )
            if (
                kind == "click"
                and not a.get("hold")
                and ADDRESS_BAR.search(str(a.get("target")))
                and BROWSERS.search(str((self._focused() or {}).get("wm_class")))
            ):
                for syms in combo_keysyms("ctrl+l"):  # it is never missed, and it selects what is in there
                    self.call("Keys", syms)
                self.last_act, self.last_kind, self.may_close = self.clock(), "key", False
                return "the address bar has the keyboard (ctrl+l)"
            x, y = self._refined(frame, a, *self._xy(frame, a))
            button = (
                3 if kind == "right_click" or a.get("button") == "right" else 2 if a.get("button") == "middle" else 1
            )
            count = 2 if kind == "double_click" else max(1, min(3, int(a.get("count") or 1)))
            held = [k for k in str(a.get("hold") or "").lower().replace(" ", "").split("+") if k]
            if any(k not in HOLD for k in held):
                raise AgentError(f"hold can be ctrl, shift or alt, not {a.get('hold')}")
            if held:
                self.call("ClickHolding", x, y, button, count, [HOLD[k] for k in held])
            else:
                self.call("Click", x, y, button, count)
            result = f"{kind} at ({a['x']},{a['y']})" + (f" with {'+'.join(held)} held" if held else "")
        elif kind == "move":
            x, y = self._xy(frame, a)
            self.call("Move", x, y)
            result = "moved"
        elif kind == "type":
            text = str(a.get("text") or "")
            if not text or len(text) > 4000:
                raise AgentError("type needs 1-4000 characters")
            self.call("TypeText", text)
            result = f"typed {len(text)} chars"
        elif kind == "key":
            try:
                combos = combo_keysyms(str(a.get("keys") or ""))
            except DesktopError as exc:
                raise AgentError(str(exc)) from exc
            for syms in combos:
                self.call("Keys", syms)
            result = f"pressed {a.get('keys')}"
        elif kind == "scroll":
            x, y = self._xy(frame, a)
            amount = max(-30, min(30, int(a.get("amount") or 3)))
            self.call("Scroll", x, y, amount)
            result = f"scrolled {amount}"
        elif kind == "drag":
            x1, y1 = self._xy(frame, a, "x1", "y1")
            x2, y2 = self._xy(frame, a, "x2", "y2")
            self.call("Drag", x1, y1, x2, y2)
            result = "dragged"
        elif kind == "draw":
            flat = a.get("points")
            if not isinstance(flat, list) or len(flat) < 4 or len(flat) % 2:
                raise AgentError("draw needs points [x1, y1, x2, y2, ...], at least two")
            line = [self._xy(frame, {"action": "draw", "x": x, "y": y}) for x, y in zip(flat[::2], flat[1::2])]
            if any(
                not (CANVAS[0] <= x <= CANVAS[2] and CANVAS[1] <= y <= CANVAS[3]) for x, y in line
            ) and self._paint_colour(frame):
                raise AgentError(
                    f"nothing drawn: part of this is beside the canvas. The canvas is x {CANVAS[0]} to {CANVAS[2]}, "
                    f"y {CANVAS[1]} to {CANVAS[3]}; left of it is the tool list. Same shape, inside it"
                )
            colour = str(a.get("color") or "")
            if colour:
                if (
                    "white" in colour
                    and (now := self.grab()).full is not None
                    and self._paint_colour(now)
                    and blank(now.full, line)
                ):
                    raise AgentError(
                        f"nothing drawn: {colour} cannot be seen on the white canvas. Take light gray or light brown"
                    )
                self._pick_colour(colour)
            self.call("Path", smooth(line) if a.get("curve") else line)
            result = f"drew a line through {len(line)} points" + (f" in {colour}" if colour else "")
        elif kind == "open":
            if not self.open_app:
                raise AgentError("open is not available")
            if TERMINALS.search(str(a.get("app") or "")) and not TERMINALS.search(self.task):
                raise AgentError(
                    "I work without a terminal. A file: open it by its full path. Sums: the Calculator, or do them yourself"
                )
            before, what = self._wins(), str(a.get("app") or "")
            front = next((w for w in before if w.get("focus")), None)
            there = next(
                (
                    w
                    for w in before
                    if not w.get("focus")
                    and w.get("title")
                    and what.strip() in (w["title"], f"{w.get('app_name') or w.get('wm_class')}: {w['title']}")
                ),
                None,
            )
            if there:  # named as in the list of open windows: that very window
                self.call("Activate", there["id"])
                self.last_act, self.last_kind, self.may_close = self.clock(), kind, False
                return f"now in front: {there.get('app_name') or there.get('wm_class')} - {there['title']}"
            if front and "/" not in what and is_app(front, what):
                self.last_act, self.last_kind, self.may_close = self.clock(), kind, False
                return (
                    f"{front.get('app_name') or what} is already open and in front, so it was not started again "
                    "(a new document: ctrl+n; to write a text file: open gnome-text-editor)"
                )
            out = self.open_app(what)
            if not out.get("ok"):
                raise AgentError(str(out.get("error") or "could not open it"))
            how, win = self._wait_window(before, what, str(out.get("app") or ""))
            if win is None:
                raise AgentError(f"launched {a.get('app')} but no new window appeared within {self.open_wait:.0f} s")
            result = f"{how}: {win.get('app_name') or win.get('wm_class')} - {win.get('title')}"
        elif kind == "wait":
            self._wait(max(0, min(5000, int(a.get("ms") or 800))) / 1000)
            result = "waited"
        else:
            raise AgentError(f"cannot act on {kind}")
        self.last_act, self.last_kind = self.clock(), kind
        self.may_close = (
            kind in CLICKS
            or kind == "type"
            and str(a.get("text")).endswith("\n")
            or kind == "key"
            and str(a.get("keys")).lower().split("+")[-1].strip() in ("enter", "return", "kp_enter")
        )
        return result

    # ---- the loop --------------------------------------------------------------------------------------
    def _windows_line(self) -> str:
        try:
            wins = [w for w in self.call("List") if not is_assistant(w)]
        except DesktopError:
            return "unknown"
        return (
            "; ".join(
                f"{'*' if w.get('focus') else ''}{w.get('app_name') or w.get('wm_class')}: {w.get('title')}"
                for w in wins[:12]
            )
            or "none"
        )

    def _dialog_line(self, home: str) -> str:
        """No normal window has the keyboard although one is open: a dialog has it. Said right when it matters, the
        short way to save gets used; the same words in the system prompt alone were ignored (a benchmark run)."""
        wins = [w for w in self._wins() if not w.get("minimized")]
        if not wins or any(w.get("focus") for w in wins):
            return ""
        return (
            "A dialog has the keyboard now. If it asks for a file name, finish it in THIS step: key ctrl+a, then type the full "
            f'path ending in \\n, like "{home}/Documents/name.txt\\n". No click into the Name field, on folders or on Save.\n'
        )

    def _paint_colour(self, frame: Frame) -> str:
        """The colour set in the paint app, read from its little square; "" if this is not that app where it always sits.
        The model misreads that square (Benchmark: light gray was "still red" for 60 steps)."""
        win = self._focused() or {}
        if (
            frame.full is None
            or (self.geo["width"], self.geo["height"]) != (1280, 720)
            or not win.get("maximized")
            or "maoschanz.drawing" not in str(win.get("wm_class")).lower()
        ):
            return ""
        spots = [frame.full.convert("RGB").getpixel((x, y)) for x in (88, 91, 94) for y in (692, 695, 698)]
        mid = sorted(spots, key=sum)[4]
        if max(math.dist(p, mid) for p in spots) > 40:
            return ""
        return min(COLOURS, key=lambda n: math.dist(COLOURS[n], mid))

    def _wait(self, seconds: float) -> None:
        """The last wait of a step ends early when something has appeared and stands still: it may be gone again soon."""
        if not self.ending or seconds <= 0.5:
            return self.sleep(seconds)
        pause, end = 0.15, self.clock() + seconds
        start = last = self.grab().digest
        still = 0
        for _ in range(round(seconds / pause)):
            self.sleep(pause)
            now = self.grab().digest
            still = still + 1 if changed(start, now) and not changed(last, now) else 0
            last = now
            if still >= 3 or self.clock() >= end:
                return None
        return None

    def _pick_colour(self, name: str) -> None:
        """Set the paint app's colour with the mouse, in its own palette, and look whether it took."""
        now = self._paint_colour(self.grab())
        if not now or name not in SWATCHES:
            raise AgentError(
                "a draw can only pick its colour in the paint app, in a full-size window in front: set it by hand"
            )
        if now == name:
            return
        escape = combo_keysyms("esc")
        for step in (escape, PAINT_SQUARE, SWATCHES[name], escape):  # an open palette or menu would swallow the click
            if step is escape:
                for syms in escape:
                    self.call("Keys", syms)
            else:
                self.call("Click", *(float(v) for v in step), 1, 1)
            self.sleep(0.15)
        for _ in range(8):
            if self._paint_colour(self.grab()) == name:
                return
            self.sleep(0.1)
        raise AgentError(f"nothing drawn: the colour did not become {name}. Look at the palette and set it by hand")

    def _paint_line(self, frame: Frame) -> str:
        name = self._paint_colour(frame)
        return name and (
            f"Paint app, this is certain: The colour set now is {name} (the next shape gets it; do not trust your eyes "
            f"on that small square). The canvas is x {CANVAS[0]} to {CANVAS[2]}, y {CANVAS[1]} to {CANVAS[3]}.\n"
        )

    def wrote(self, since: float, most: int = 8) -> list[str]:
        """Files written since then that can be ours. The home folder is shared: while other agents work, only those
        that the task or a window here names."""
        names = changed_files(since)
        if names and not self.alone():
            here = " ".join([self.task, *(str(w.get("title")) for w in self.call("List"))]).lower()
            names = [n for n in names if os.path.basename(n).rsplit(".", 1)[0].lower() in here]
        return names[:most]

    def _files_line(self) -> str:
        return ", ".join(self.wrote(self.began)) or "none"

    def _messages(self, task: str, frame: Frame, history: list[str], note: str) -> list:
        home = os.path.expanduser("~").rstrip("/")
        clip = self._clip()
        text = (
            (f"EARLIER, only to know what the task refers to:\n{self.background}\n" if self.background else "")
            + f"TASK: {self._whole(task)}\nScreenshot: {frame.width}x{frame.height}.\n"
            f'The home folder is {home}: a dialog or file list showing "{os.path.basename(home)}" IS the home folder.\n'
            f"Open windows (* = focused): {self._windows_line()}\n"
            f"Files saved, renamed or moved on disk since you began (this is certain): {self._files_line()}\n"
            f"{self._dialog_line(home)}{self._paint_line(frame)}"
            f"Done so far:\n"
            + ("\n".join(history[-12:]) or "(nothing yet)")
            + (f"\nPROGRESS you noted: {self.progress}" if self.progress else "")
            + (f"\nRESULT OF LAST STEP: {note}" if note else "")
            + "\nNext JSON:"
        )
        return [
            {"role": "system", "content": AGENT_PROMPT},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": text},
                    *([{"type": "video_url", "video_url": {"url": clip}}] if clip else []),
                    {"type": "image_url", "image_url": {"url": frame.url}},
                ],
            },
        ]

    def _whole(self, task: str) -> str:
        """The task and everything the user added while it ran."""
        return task + "".join(f'\nTHE USER SAID WHILE YOU WORK: "{t}"' for t in self.said)

    def _check_done(self, task: str, frame: Frame, claim: str, history: list[str]) -> str:
        """Independent look at the newest frame before accepting done. Returns what is missing ('' = ok)."""
        text = (
            f"TASK: {self._whole(task)}\nThe agent claims it is finished: {claim}\nIts last steps:\n"
            + "\n".join(history[-6:])
            + f"\nOpen windows (* = focused): {self._windows_line()}\nFiles saved, renamed or moved on disk since it began "
            f"(this is certain): {self._files_line()}\nLook at this screenshot and these steps. Is every part "
            "of the task complete? Not complete: an unsaved marker in a title, a dialog still open, an error, a part nobody did. "
            "What was done earlier and is not on screen any more counts as done. Compare the list of files on disk with the task: a "
            "file that was to be saved, renamed or moved must be there with the right name AND in the folder the task names; "
            "the same name in another folder is the wrong file. "
            'Reply only JSON {"complete": true|false, "missing": "what is not done yet"}.'
        )
        try:
            reply = self.chat(
                [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": text},
                            {"type": "image_url", "image_url": {"url": frame.url}},
                        ],
                    }
                ],
                schema=VERIFY_SCHEMA,
            )
            raw = reply[reply.find("{") :]
            verdict, _ = json.JSONDecoder().raw_decode(raw)
        except (ValueError, OSError, AttributeError):
            return "the completion check could not read the screen; look again and confirm"
        if verdict.get("complete") is True:
            return ""
        return str(verdict.get("missing") or "the screen does not show the task finished")[:200]

    def _finish(self, status: str, summary: str, steps: int, started: float, history: list[str]) -> dict:
        return {
            "ok": status == "done",
            "status": status,
            "summary": summary,
            "steps": steps,
            "seconds": round(self.clock() - started, 2),
            "log": history[-20:],
            **({"needs_confirmation": True} if status == "ask" else {}),
        }

    def _held(self) -> bool:
        """Wait out the owner's own work in the picture. True if the user did anything."""
        held = False
        while self.hold is not None and not self.should_stop() and self.hold():
            held = self.visited = True
            self.sleep(0.2)
        return held

    def run(self, task: str) -> dict:
        over = threading.Event()
        if self.clip and self.film_every:
            threading.Thread(target=self._roll, args=(over,), daemon=True).start()
        before = self._own_windows()
        try:
            return self._run(task)
        finally:
            over.set()
            if self.mine is not None and not self.visited:
                self.mine |= {w["id"] for w in self._wins()} - before

    def _own_windows(self) -> set:
        """Tidy up after earlier tasks, then: which windows are there before this one starts."""
        if self.mine is None:
            return set()
        try:
            tidy(self.call, self.mine, self.sleep)
        except DesktopError:
            pass  # the run itself says what is wrong with the desktop
        return {w["id"] for w in self._wins()}

    def _run(self, task: str) -> dict:
        started = self.clock()
        self.began = time.time()
        self.task = task
        history: list[str] = []
        note = ""
        bad_replies = 0
        rejected = 0
        stuck = 0
        dead = 0
        dead_acts: list[list[dict]] = []
        last_sig = None
        steps = 0
        offline = 0
        seen_before: list = []  # [step, screen, times]: the same pair again and again is a circle
        try:
            frame = self.grab()
        except DesktopError as exc:
            return self._finish("unavailable", str(exc), 0, started, history)
        while True:
            if self._held():
                frame = self.settle(self.grab())
                note = "the user used this desktop just now; the screen may have changed. Go on from what it shows"
                dead, stuck, dead_acts = 0, 0, []
            if self.should_stop():
                return self._finish("stopped", "you pressed stop", steps, started, history)
            for words in self.inbox.take():
                self.said.append(words)
                self.task = self._whole(task)
                history.append(f'the user said: "{words}"')
                note = f'The user just said: "{words}". Follow that now'
                dead, stuck, rejected, dead_acts = 0, 0, 0, []
                seen_before.clear()
            if self.max_steps is not None and steps >= self.max_steps:
                return self._finish(
                    "step_limit", f"stopped after {steps} steps without finishing", steps, started, history
                )
            if self.max_seconds is not None and self.clock() - started > self.max_seconds:
                return self._finish("timeout", f"stopped after {self.max_seconds:.0f} s", steps, started, history)
            try:
                # temperature 0 + the same screen = the same answer: after a step that changed nothing,
                # shake the decision loose (one batch repeated 4x on an unchanged screen)
                temp = 0.0 if dead == 0 and stuck == 0 and bad_replies == 0 else min(0.7, 0.3 + 0.1 * (dead + stuck))
                # fast answers while it goes well; after two dead steps it is worth ~5 s of thinking
                extra = {"think": True} if dead >= 2 and bad_replies == 0 else {}
                asked = self.clock()
                reply = self.chat(
                    self._messages(task, frame, history, note), temperature=temp, schema=STEP_SCHEMA, **extra
                )
                thought = self.clock() - asked
                acts = parse_actions(reply)
                seen = parse_field(reply)[:300]
                self.progress = parse_field(reply, "progress") or self.progress
                if self.on_say and parse_field(reply, "say"):
                    self.on_say(parse_field(reply, "say"))
                offline = 0
            except ff_llm.Interrupted:
                continue  # the user spoke or pressed stop: look again with that in mind
            except (ValueError, json.JSONDecodeError) as exc:
                bad_replies += 1
                if bad_replies >= 3:
                    return self._finish(
                        "model_error",
                        f"the model kept answering without a valid action ({exc})",
                        steps,
                        started,
                        history,
                    )
                note = f"your reply was not valid ({exc}); answer with ONE JSON object"
                continue
            except OSError as exc:
                if self.clip and getattr(exc, "status", 0) == 400:
                    self.clip = False  # this model takes no video: pictures only from here on
                    continue
                offline += 1
                if offline > 3 or 400 <= getattr(exc, "status", 0) < 500:
                    return self._finish("model_error", f"the model is unreachable: {exc}", steps, started, history)
                self.sleep(2.0**offline)  # it may just be restarting
                frame = self.grab()
                continue
            bad_replies = 0
            if self.should_stop() or (self.hold is not None and self.hold()):
                continue  # decided on a screen the user is changing right now: drop it, wait, look again
            steps += 1
            first = acts[0]
            if first["action"] == "done" and self.verify and rejected < 2:
                try:
                    missing = self._check_done(task, frame, str(first.get("summary") or ""), history)
                except ff_llm.Interrupted:
                    continue
                if missing:
                    rejected += 1
                    note = f"NOT DONE yet, a check of the screen says: {missing}. Finish it."
                    history.append(f"{steps}. done rejected: {missing}")
                    continue
            if first["action"] in TERMINAL_STATUS:
                text = str(first.get("summary") or first.get("question") or first.get("reason") or "")
                history.append(f"{steps}. {first['action']}: {text}")
                return self._finish(first["action"], text, steps, started, history)
            if self._user_took_over():
                return self._finish(
                    "stopped", "you took over the mouse or keyboard, so I stopped", steps, started, history
                )
            blocked = next((a for a in acts if is_dead(a, dead_acts)), None)
            if blocked is not None:
                dead += 1
                note = (
                    f"BLOCKED: {json.dumps(blocked)[:160]} already ran twice on this same screen and changed nothing, so I did "
                    "not run it again. Choose a DIFFERENT action: the keyboard (enter, tab, a shortcut), another element, "
                    "or check what the screen is really showing"
                )
                history.append(f"{steps}. saw: {seen[:160]} | blocked repeat: {json.dumps(blocked)[:200]}")
                if dead >= 5:
                    return self._finish(
                        "stuck", "every action I tried changed nothing, so I stopped", steps, started, history
                    )
                before, frame = frame, self.settle(self.grab())
                if changed(before.digest, frame.digest):  # it only took longer than expected
                    dead, stuck, dead_acts, note = (
                        0,
                        0,
                        [],
                        "the screen has changed meanwhile: go on from what it shows NOW",
                    )
                continue
            before = frame
            results, refused, acted = [], False, time.time()
            try:
                for a in acts:
                    if a["action"] in TERMINAL_STATUS or self.inbox.pending() or self.should_stop():
                        break
                    self.ending = a is acts[-1]
                    results.append(self.act(frame, a))
                note_err = ""
            except ff_llm.Interrupted:
                note_err = "the user spoke, the rest of that step was not done"
            except ff_gate.Declined as exc:
                return self._finish("ask", f"I did not do this without a yes: {exc}", steps, started, history)
            except (AgentError, ff_gate.Denied) as exc:
                note_err, refused = f"ERROR: {exc}", isinstance(exc, ff_gate.Denied)
            except DesktopError as exc:
                return self._finish("unavailable", str(exc), steps, started, history)
            self.sleep(0.15)
            frame = self.settle(self.grab())
            late, wrote = self.clock() + self.late, []
            saving = any(may_save(x) for x in acts[: len(results)])
            while (
                not changed(before.digest, frame.digest)
                and not (wrote := saving and self.wrote(acted - 0.02, most=3))
                and not note_err
                and self.clock() < late
                and any(x["action"] in CLICKS | {"key", "type", "open"} for x in acts)
                and not self.inbox.pending()
            ):
                self.sleep(0.25)
                frame = self.grab()
            moved = changed(before.digest, frame.digest)
            wrote = wrote or saving and self.wrote(acted - 0.02, most=3)
            sig = json.dumps(acts, sort_keys=True)
            stuck = stuck + 1 if (not moved and sig == last_sig) or note_err and sig == last_sig else 0
            only_wait = all(x["action"] == "wait" for x in acts)
            dead = 0 if moved or only_wait or wrote else dead + 1
            if moved or wrote:
                dead_acts = []
            elif not only_wait:
                # what the gate refused never ran, so it may come again (with a name, say)
                tried = acts[: len(results)] if refused else acts
                dead_acts.append([x for x in tried if x["action"] in CLICKS | {"key", "type", "open"}])
            last_sig = sig
            summary = ", ".join(results) or "nothing"
            note = (
                (note_err + "; " if note_err else "")
                + summary
                + ("; the screen changed" if moved else "; the screen did not change")
                + (
                    f". This step wrote {', '.join(wrote)} to disk, this is certain: it IS saved, whatever dot you think the title shows"
                    if wrote
                    else ""
                )
            )
            if results or not refused:
                note += (
                    ". That step already ran: continue from what the screenshot shows NOW "
                    "(repeat it only if the screenshot proves it is needed again)"
                )
            key = step_key(acts)
            again = next((e for e in seen_before if e[0] == key and not changed(e[1], before.digest)), None)
            if again is None:
                seen_before.append(again := [key, before.digest, 0])
            again[2] += 1
            if again[2] >= CIRCLES:
                note += (
                    f". You are going in circles: this same step on this same screen ran {again[2]} times. "
                    "Think about what keeps undoing it and take a really different way"
                )
                dead = max(dead, 2)  # think before the next step
            if dead >= 2:
                note += (
                    f". WARNING: your last {dead} actions changed nothing on screen. Do NOT click near there again: "
                    "use the keyboard (tab, enter, a shortcut), a clearly different element, or wait for loading"
                )
            history.append(f"{steps}. saw: {seen[:160]} | did: {json.dumps(acts)[:260]} -> {note[:200]}")
            if self.on_step:
                self.on_step(
                    {"step": steps, "saw": seen, "actions": acts, "result": note[:160], "thought_s": round(thought, 2)}
                )
            if again[2] >= 2 * CIRCLES:
                return self._finish("stuck", "I kept going in circles, so I stopped", steps, started, history)
            if stuck >= 3 or dead >= 5:
                return self._finish(
                    "stuck", "the same action kept doing nothing, so I stopped", steps, started, history
                )
