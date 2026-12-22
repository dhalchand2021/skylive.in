"""The project's safety gate (freefall.safety.SafetyGate) in front of everything this client injects.

The gate decides allow, ask or refuse for each action. This file only tells it what it cannot see on a
Wayland desktop: which element was clicked last, so which one has the keyboard, and which app is in front.
Asking goes to the person at the window; with nobody there, or no answer in 60 s, the answer is no.
"""

from __future__ import annotations

import asyncio
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
# installed next to the app, or this file inside a checkout of the repository
PACKAGE = (HERE / "brain", HERE.parents[1] / "src" if len(HERE.parents) > 1 else HERE)
# Apps with nothing to send, buy or sign in to: Return there starts a line, names a file or calculates.
LOCAL_APPS = {
    "org.gnome.texteditor",
    "org.gnome.gedit",
    "gedit",
    "org.gnome.calculator",
    "gnome-calculator",
    "com.github.maoschanz.drawing",
}
BROWSERS = ("chrome", "chromium", "firefox", "epiphany")
ADDRESS_BAR = {"role": "field", "title": "Address and search bar"}
CLICKS = {"click": "click", "double_click": "double", "right_click": "click"}
ASK_SECONDS = 60.0


class GateMissing(RuntimeError):
    pass


class Denied(Exception):
    """Refused by a rule; the model may try something else."""


class Declined(Exception):
    """The person said no, or nobody was there to say yes."""


def load():
    for folder in PACKAGE:
        if (folder / "freefall" / "safety" / "gate.py").is_file() and str(folder) not in sys.path:
            sys.path.append(str(folder))
    try:
        from freefall.act.keys import parse_combo
        from freefall.commands import Command
        from freefall.safety.gate import SafetyGate, Verdict
    except ImportError as exc:
        raise GateMissing(f"the safety gate is not installed, so I do not touch the desktop ({exc})") from exc
    return SafetyGate, Verdict, Command, parse_combo


def from_config(cfg: dict, confirm) -> "Gate | None":
    """On unless the config says no. Missing while it is on: nothing is allowed to act."""
    if cfg.get("safety_gate", True) is False:
        return None
    return Gate(confirm)


def _name(a: dict) -> str:
    """What the model says it clicks; it often writes that only in "reason"."""
    return str(a.get("target") or a.get("text") or a.get("reason") or "").strip()


class Gate:
    def __init__(self, confirm=None):
        safety_gate, self.verdict, self.command, self.parse_combo = load()
        self.confirm = confirm
        self.question = ""
        self.gate = safety_gate(platform="linux", live=True, confirm=self._ask)
        self.focus: dict | None = None  # the element that has the keyboard, as far as we know
        self.window = None

    async def _ask(self, cmd, verdict) -> bool:
        return bool(self.confirm and self.confirm(f"{self.question} ({verdict.reason})"))

    def check(self, action: dict, window: dict | None, task: str) -> None:
        """Returns if the action may run; raises Denied or Declined."""
        window = window or {}
        if window.get("id") != self.window:
            self.window, self.focus = window.get("id"), None
        for cmd, targets, words in self._commands(action, window):
            self.question = words
            verdict = asyncio.run(self._decide(cmd, targets, window, task))
            if verdict.action == "deny":
                asked = "not confirmed" in verdict.reason
                raise (Declined if asked else Denied)(f"{words}: {verdict.reason}")
        self._follow(action, window)

    async def _decide(self, cmd, targets: list, window: dict, task: str):
        if self._local(window) and (cmd.verb == "type" or cmd.args.get("keys") == ["return"]):
            verdict = (self.gate.text_rules(cmd.args["text"]) if cmd.verb == "type" else None) or self.verdict("allow")
        else:
            verdict = await self.gate.assess(cmd, None, f"task: {task}", targets=targets)
        return await self.gate.finalize(cmd, verdict)

    @staticmethod
    def _local(window: dict) -> bool:
        return str(window.get("wm_class") or "").lower() in LOCAL_APPS

    def _commands(self, a: dict, window: dict):
        """(command, what it lands on, the question in plain words) for one agent action."""
        kind, app = a["action"], str(window.get("app_name") or window.get("wm_class") or "the desktop")
        name = _name(a) if kind in CLICKS else ""
        if kind in CLICKS and not name:  # it could be any button, and the gate can only judge what it is told
            raise Denied(f'{kind} at ({a.get("x")},{a.get("y")}): say in "target" what is there')
        focus = [self.focus] if self.focus else []
        if kind in CLICKS:
            yield (
                self.command(CLICKS[kind], {"x": a.get("x"), "y": a.get("y")}, f"click {a.get('x')} {a.get('y')}"),
                [{"role": "button", "title": name}],
                f'Click "{name}" in {app}',
            )
        elif kind in ("drag", "draw"):
            yield self.command("drag", {}, "drag"), [], f"Drag in {app}"
        elif kind == "type":
            text = str(a.get("text") or "")
            last = text.endswith("\n")
            body = text[:-1] if last else text
            lines = body.split("\n") if self._local(window) else [body]
            for i, part in enumerate(lines):
                if part:
                    yield self.command("type", {"text": part}, f"type {part!r}"), focus, f'Type "{part[:80]}" in {app}'
                if last or i < len(lines) - 1:
                    yield self.command("press", {"keys": ["return"]}, "press return"), focus, f"Press Enter in {app}"
        elif kind == "key":
            for combo in (
                c.strip() for c in str(a.get("keys") or "").replace(";", ",").replace(" then ", ",").split(",")
            ):
                if combo:
                    # unknown to the project's key list: handed over as it is, so the score decides
                    keys = self.parse_combo(combo) or combo.lower().split("+")
                    yield self.command("press", {"keys": keys}, f"press {combo}"), focus, f"Press {combo} in {app}"

    def _follow(self, a: dict, window: dict) -> None:
        """Keep track of what has the keyboard after the action."""
        kind, keys = a["action"], str(a.get("keys") or "").lower().replace(" ", "")
        if kind in CLICKS:
            name = _name(a)
            self.focus = {"role": "field", "title": name} if name else None
        elif (
            kind == "key"
            and any(b in str(window.get("wm_class") or "").lower() for b in BROWSERS)
            and keys.split(",")[-1] in ("ctrl+l", "ctrl+t", "alt+d", "f6")
        ):
            self.focus = dict(ADDRESS_BAR)
        elif (kind == "key" and any(k in keys for k in ("tab", "enter", "return", "esc"))) or (
            kind == "type" and ("\n" in str(a.get("text")) or "\t" in str(a.get("text")))
        ):
            self.focus = None


class DoubleEscape:
    """Esc twice within a second stops everything, as in every Freefall client."""

    def __init__(self, window_s: float = 1.0):
        self.window_s, self.last = window_s, None

    def press(self, t: float | None = None) -> bool:
        t = time.monotonic() if t is None else t
        twice = self.last is not None and 0 <= t - self.last <= self.window_s
        self.last = None if twice else t
        return twice


class Question:
    """Blocks the agent's thread until the person answers in the window. No answer is a no."""

    def __init__(self, show, hide, seconds: float = ASK_SECONDS, record=lambda event, info: None):
        self.show, self.hide, self.seconds, self.record = show, hide, seconds, record
        self.answered, self.yes, self.open = threading.Event(), False, False

    def __call__(self, text: str) -> bool:
        self.answered.clear()
        self.yes, self.open = False, True
        self.show(text)
        self.record("question", {"text": text})
        self.answered.wait(self.seconds)
        self.open = False
        self.hide()
        self.record("answer", {"text": text, "yes": self.yes})
        return self.yes

    def answer(self, yes: bool) -> None:
        if self.open:
            self.yes = yes
            self.answered.set()
