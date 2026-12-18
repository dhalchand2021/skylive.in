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
import os
import re
import tempfile
import time
from dataclasses import dataclass, field

import ff_gate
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
    "move",
    "open",
    "wait",
    "done",
    "ask",
    "fail",
}
TERMINAL_STATUS = {"done", "ask", "fail"}
MAX_BATCH = 6

AGENT_PROMPT = """You operate a Linux GNOME desktop with mouse and keyboard to finish the user's task.
Each turn you get the task, what you did so far, the open windows and a fresh screenshot WIDTHxHEIGHT given below.
Coordinates are pixels in THAT screenshot: x from the left edge, y from the top. Click the CENTER of the element.

Reply with JSON {"screen": "...", "actions": [ ... ]}. "screen" FIRST: in under 30 words, what the screenshot
shows that matters now (which window/dialog is in front, what is selected or filled in, what changed since your
last step). Then "actions": usually ONE action, or a short batch (max 6) only when you are sure of every
step without looking again, e.g. click a field, type, press enter. Each action is one of:
  {"action":"click","x":X,"y":Y,"target":"Save button"}  also "double_click", "right_click"; ALWAYS name
                                            the target (its visible label/role) so the click can be checked
  {"action":"type","text":"..."}            types into the focused field; "\\n" presses Enter
  {"action":"key","keys":"ctrl+s"}          shortcuts: ctrl+l, ctrl+t, enter, esc, tab, alt+left, ctrl+a ...
  {"action":"scroll","x":X,"y":Y,"amount":N} N>0 scrolls down, N<0 up, in wheel notches (3-10 typical)
  {"action":"drag","x1":X,"y1":Y,"x2":X,"y2":Y}
  {"action":"open","app":"firefox"}         launch or focus an app by name
  {"action":"wait","ms":800}                when something is still loading
  {"action":"done","summary":"what is now true on screen"}
  {"action":"ask","question":"..."}         STOP and ask before sending a message/email/post, buying or paying,
                                            deleting anything, or entering passwords; also when the task is unclear
  {"action":"fail","reason":"..."}          only after real attempts, say what blocks you
Rules:
- Look at the screenshot before acting; never assume a click worked: the next screenshot shows the result.
- Prefer keyboard shortcuts and typing (ctrl+l then a URL in browsers, a search box) over many clicks.
- Before typing, make sure the right field is focused (click it first).
- If the screen did not change after your action, try something different, do not repeat it.
- Say done only when the screenshot SHOWS the task finished (file saved, page loaded, message visible).
- Never type into a terminal. Never close or touch windows the task does not need.
- To start an app use the open action (never the overview or app grid). It reports the window that appeared.
- One task at a time per window: finish every part the task names (e.g. SAVE after editing) before done.
GNOME know-how:
- Text Editor: ctrl+n new document, ctrl+h find and replace (the find field already has the keyboard, do NOT click
  it: in one batch ctrl+h, ctrl+a, type the find text, tab, ctrl+a, type the new text; look, then click
  "Replace All"), ctrl+s save, ctrl+shift+s save as. An unsaved document shows a dot or * in its title.
- Save dialogs: the Name field is at the top and already selected: ctrl+a, type the name, press enter. The dialog
  usually opens in the home folder already; only if the task names ANOTHER folder, click that folder first (a
  click on an item that is already selected changes nothing - that is not an error). If asked to replace, confirm.
- Files: type a file's name to select it, F2 renames the selection (ctrl+a, type the new name, enter),
  ctrl+shift+n makes a new folder (type its name, enter), ctrl+l types a path.
- Firefox: ctrl+l focuses the address bar; type a URL or search words and press enter. Close first-run popups.
- Icon without a label and not sure which it is? "move" onto it and look: a tooltip with its name appears.
- Drawing / paint apps: pick a tool in the left toolbar, then DRAG on the white canvas to draw; ctrl+s saves.
- Calculator: type the expression and press enter; the result shows at the top. Never click its number keys.
- If the task describes a slow way (press this key, then that button) and typing or a shortcut gives the same
  result, use the fast way: the result counts, not the route."""


_NUM = {"type": "number"}
_STR = {"type": "string"}
STEP_SCHEMA = {
    "type": "object",
    "properties": {
        "screen": {"type": "string", "maxLength": 300},
        "actions": {
            "type": "array",
            "minItems": 1,
            "maxItems": MAX_BATCH,
            "items": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": sorted(ACTIONS)},
                    "target": _STR,
                    "x": _NUM,
                    "y": _NUM,
                    "x1": _NUM,
                    "y1": _NUM,
                    "x2": _NUM,
                    "y2": _NUM,
                    "amount": _NUM,
                    "count": _NUM,
                    "ms": _NUM,
                    "text": _STR,
                    "keys": _STR,
                    "app": _STR,
                    "summary": _STR,
                    "question": _STR,
                    "reason": _STR,
                },
                "required": ["action"],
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
    if len(a) != len(b):
        return True
    n = 0
    for x, y in zip(a, b):
        if abs(x - y) > level:
            n += 1
            if n > pixels:
                return True
    return False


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


def parse_screen(text: str) -> str:
    try:
        raw = (text or "").strip()
        obj, _ = json.JSONDecoder().raw_decode(raw[raw.find("{") :])
        return str(obj.get("screen") or "")[:300] if isinstance(obj, dict) else ""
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
    return acts


def http_chat(cfg: dict):
    """chat(messages) -> text, against any OpenAI-compatible vision model."""
    import urllib.request

    def chat(messages: list, temperature: float = 0.0, schema: dict | None = None, think: bool = False) -> str:
        body = {
            "model": cfg["chat_model"],
            "messages": messages,
            "max_tokens": 2500 if think else int(cfg.get("agent_max_tokens", 600)),
            "temperature": temperature,
            "chat_template_kwargs": {"enable_thinking": think, "thinking": think},
        }
        if schema:  # vLLM structured output: the reply is valid JSON of this shape, never prose
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "reply", "schema": schema}}
        req = urllib.request.Request(cfg["chat_url"], json.dumps(body).encode(), {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=float(cfg.get("chat_timeout_seconds", 90))) as resp:
            data = json.load(resp)
        return ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""

    return chat


CLICKS = {"click", "double_click", "right_click"}
KEY_PAUSE = 0.3  # s between a click/shortcut and typing: it may have opened the window or field to type in
DEAD_RADIUS = 25  # frame px: a "new" click this close to a dead one is the same click


def is_dead(a: dict, dead: list[dict]) -> bool:
    """True if this action already ran on the current screen and changed nothing."""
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


class Agent:
    def __init__(
        self,
        call,
        chat,
        sleep=time.sleep,
        clock=time.monotonic,
        open_app=None,
        max_steps: int = 40,
        max_seconds: float = 300.0,
        settle_max: float = 1.5,
        on_step=None,
        verify: bool = True,
        open_wait: float = 12.0,
        refine: bool = True,
        hold=None,
        should_stop=None,
        gate=None,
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

    def settle(self, frame: Frame) -> Frame:
        """Watch the screen (~8 fps) until two frames in a row match or settle_max passes: the model decides
        on the finished result of its action, never on a half-drawn one."""
        deadline = self.clock() + self.settle_max
        while self.clock() < deadline:
            self.sleep(0.12)
            nxt = self.grab()
            if not changed(frame.digest, nxt.digest):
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

    def _wait_window(self, before: set) -> dict | None:
        """An app counts as open when its window exists (a launched process alone proves nothing)."""
        deadline = self.clock() + self.open_wait
        while True:
            new = [w for w in self._wins() if w.get("id") not in before]
            if new:
                return next((w for w in new if w.get("focus")), new[0])
            if self.clock() >= deadline:
                return None
            self.sleep(0.3)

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
        """Zoomed second look: crop 640x360 full-res pixels around the point, show it 2x, ask for the target again.
        Fixes the small misses (a link 140 px off) that cost whole steps. Keeps the point if not found."""
        target = str(a.get("target") or a.get("text") or "").strip()  # under the schema it sometimes uses "text"
        full = frame.full
        if not (self.refine and target and full is not None):
            return x, y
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
                return x, y
            rx, ry = float(got["x"]), float(got["y"])
        except (ValueError, TypeError, KeyError, OSError, AttributeError):
            return x, y
        if not (0 <= rx < cw * 2 and 0 <= ry < ch * 2):
            return x, y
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
        if self.gate is not None and kind in ("type", "key", "drag", *CLICKS):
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
            x, y = self._refined(frame, a, *self._xy(frame, a))
            button = (
                3 if kind == "right_click" or a.get("button") == "right" else 2 if a.get("button") == "middle" else 1
            )
            count = 2 if kind == "double_click" else max(1, min(3, int(a.get("count") or 1)))
            self.call("Click", x, y, button, count)
            result = f"{kind} at ({a['x']},{a['y']})"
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
        elif kind == "open":
            if not self.open_app:
                raise AgentError("open is not available")
            before = {w.get("id") for w in self._wins()}
            out = self.open_app(str(a.get("app") or ""))
            if not out.get("ok"):
                raise AgentError(str(out.get("error") or "could not open it"))
            win = self._wait_window(before)
            if win is None:
                raise AgentError(f"launched {a.get('app')} but no new window appeared within {self.open_wait:.0f} s")
            result = f"window appeared: {win.get('app_name') or win.get('wm_class')} - {win.get('title')}"
        elif kind == "wait":
            self.sleep(max(0, min(5000, int(a.get("ms") or 800))) / 1000)
            result = "waited"
        else:
            raise AgentError(f"cannot act on {kind}")
        self.last_act, self.last_kind = self.clock(), kind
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

    def _messages(self, task: str, frame: Frame, history: list[str], note: str) -> list:
        home = os.path.expanduser("~").rstrip("/")
        text = (
            f"TASK: {task}\nScreenshot: {frame.width}x{frame.height}.\n"
            f'The home folder is {home}: a dialog or file list showing "{os.path.basename(home)}" IS the home folder.\n'
            f"Open windows (* = focused): {self._windows_line()}\n"
            f"Done so far:\n"
            + ("\n".join(history[-12:]) or "(nothing yet)")
            + (f"\nRESULT OF LAST STEP: {note}" if note else "")
            + "\nNext JSON:"
        )
        return [
            {"role": "system", "content": AGENT_PROMPT},
            {
                "role": "user",
                "content": [{"type": "text", "text": text}, {"type": "image_url", "image_url": {"url": frame.url}}],
            },
        ]

    def _check_done(self, task: str, frame: Frame, claim: str) -> str:
        """Independent look at the newest frame before accepting done. Returns what is missing ('' = ok)."""
        text = (
            f"TASK: {task}\nThe agent claims it is finished: {claim}\nLook ONLY at this screenshot. Is every part "
            "of the task visibly complete (e.g. saved files show no unsaved marker, the page/result is shown)? "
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
            held = True
            self.sleep(0.2)
        return held

    def run(self, task: str) -> dict:
        started = self.clock()
        self.task = task
        history: list[str] = []
        note = ""
        bad_replies = 0
        rejected = 0
        stuck = 0
        dead = 0
        dead_acts: list[dict] = []
        last_sig = None
        steps = 0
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
            if steps >= self.max_steps:
                return self._finish(
                    "step_limit", f"stopped after {steps} steps without finishing", steps, started, history
                )
            if self.clock() - started > self.max_seconds:
                return self._finish("timeout", f"stopped after {self.max_seconds:.0f} s", steps, started, history)
            try:
                # temperature 0 + the same screen = the same answer: after a step that changed nothing,
                # shake the decision loose (one batch repeated 4x on an unchanged screen)
                temp = 0.0 if dead == 0 and stuck == 0 and bad_replies == 0 else min(0.7, 0.3 + 0.1 * (dead + stuck))
                # fast answers while it goes well; after two dead steps it is worth ~5 s of thinking
                extra = {"think": True} if dead >= 2 and bad_replies == 0 else {}
                reply = self.chat(
                    self._messages(task, frame, history, note), temperature=temp, schema=STEP_SCHEMA, **extra
                )
                acts = parse_actions(reply)
                seen = parse_screen(reply)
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
                return self._finish("model_error", f"the model is unreachable: {exc}", steps, started, history)
            bad_replies = 0
            if self.should_stop() or (self.hold is not None and self.hold()):
                continue  # decided on a screen the user is changing right now: drop it, wait, look again
            steps += 1
            first = acts[0]
            if first["action"] == "done" and self.verify and rejected < 2:
                missing = self._check_done(task, frame, str(first.get("summary") or ""))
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
                    f"BLOCKED: {json.dumps(blocked)[:160]} already ran on this same screen and changed nothing, so I did "
                    "not run it again. Choose a DIFFERENT action: the keyboard (enter, tab, a shortcut), another element, "
                    "or check what the screen is really showing"
                )
                history.append(f"{steps}. saw: {seen[:160]} | blocked repeat: {json.dumps(blocked)[:200]}")
                if dead >= 5:
                    return self._finish(
                        "stuck", "every action I tried changed nothing, so I stopped", steps, started, history
                    )
                continue
            before = frame
            results, refused = [], False
            try:
                for a in acts:
                    if a["action"] in TERMINAL_STATUS:
                        break
                    results.append(self.act(frame, a))
                note_err = ""
            except ff_gate.Declined as exc:
                return self._finish("ask", f"I did not do this without a yes: {exc}", steps, started, history)
            except (AgentError, ff_gate.Denied) as exc:
                note_err, refused = f"ERROR: {exc}", isinstance(exc, ff_gate.Denied)
            except DesktopError as exc:
                return self._finish("unavailable", str(exc), steps, started, history)
            self.sleep(0.15)
            frame = self.settle(self.grab())
            moved = changed(before.digest, frame.digest)
            sig = json.dumps(acts, sort_keys=True)
            stuck = stuck + 1 if (not moved and sig == last_sig) or note_err and sig == last_sig else 0
            only_wait = all(x["action"] == "wait" for x in acts)
            dead = 0 if moved or only_wait else dead + 1
            if moved:
                dead_acts = []
            elif not only_wait:
                # what the gate refused never ran, so it may come again (with a name, say)
                tried = acts[: len(results)] if refused else acts
                dead_acts.extend(x for x in tried if x["action"] in CLICKS | {"key", "type", "open"})
            last_sig = sig
            summary = ", ".join(results) or "nothing"
            note = (
                (note_err + "; " if note_err else "")
                + summary
                + ("; the screen changed" if moved else "; the screen did not change")
            )
            if results or not refused:
                note += (
                    ". That step already ran: continue from what the screenshot shows NOW "
                    "(repeat it only if the screenshot proves it is needed again)"
                )
            if dead >= 2:
                note += (
                    f". WARNING: your last {dead} actions changed nothing on screen. Do NOT click near there again: "
                    "use the keyboard (tab, enter, a shortcut), a clearly different element, or wait for loading"
                )
            history.append(f"{steps}. saw: {seen[:160]} | did: {json.dumps(acts)[:260]} -> {note[:200]}")
            if self.on_step:
                self.on_step({"step": steps, "saw": seen, "actions": acts, "result": note[:160]})
            if stuck >= 3 or dead >= 5:
                return self._finish(
                    "stuck", "the same action kept doing nothing, so I stopped", steps, started, history
                )
