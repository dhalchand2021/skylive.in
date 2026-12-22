"""What the app shows, as plain data built from the client's JSON events.

No GTK and no clock of its own: callers pass `now`, so every rule is testable.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import asdict, dataclass, field

HISTORY = 200
# As on the Mac (BuddyModel.approveSettle): a key or click already on its way
# when the question appears cannot approve it.
APPROVE_SETTLE = 0.5
DONE_SHOWN = 4.0

LABELS = {
    "Thinking": "thinking",
    "Working": "working",
    "Paused": "paused",
    "Waiting for you": "waiting",
}
WORDS = {
    "idle": "Ready",
    "listening": "Listening",
    "thinking": "Thinking",
    "working": "Working",
    "waiting": "Waiting for you",
    "paused": "Paused",
    "error": "Error",
    "done": "Done",
}

# verb: (planned, done). A dry run shows what it would do, so never "Clicked".
VERBS = {
    "click": ("Click", "Clicked"),
    "move": ("Move the pointer", "Moved the pointer"),
    "drag": ("Drag", "Dragged"),
    "scroll": ("Scroll", "Scrolled"),
    "type": ("Type", "Typed"),
    "press": ("Press", "Pressed"),
    "hold": ("Hold", "Held"),
    "release": ("Release", "Released"),
    "focus": ("Focus", "Focused"),
    "open": ("Open", "Opened"),
    "copy": ("Copy", "Copied"),
    "wait": ("Wait", "Waited"),
}
# Lines that only talk: `say` arrives as its own event, the rest are the
# model's bookkeeping. None is a step the user would look for.
SILENT = ("say", "done", "note", "task")


def describe(line: str, acted: bool) -> str:
    """A command line in plain words: `type "Jev"` is `Typed "Jev"`."""
    verb, _, rest = line.strip().partition(" ")
    words = VERBS.get(verb)
    if words is None:
        return line.strip()
    said = words[1 if acted else 0]
    quoted = re.search(r'"((?:[^"\\]|\\.)*)"', rest)
    if quoted:
        return f"{said} \u201c{quoted[1]}\u201d"
    if verb in ("press", "hold", "release", "scroll", "focus") and rest:
        return f"{said} {rest}"
    return said


def duration(seconds: float) -> str:
    if seconds < 10:
        return f"{seconds:.1f} s"
    if seconds < 60:
        return f"{seconds:.0f} s"
    return f"{seconds / 60:.0f} min" if seconds < 3600 else f"{seconds / 3600:.0f} h"


def ago(seconds: float) -> str:
    if seconds < 3600:
        return f"{max(1, int(seconds // 60))} m"
    return f"{int(seconds // 3600)} h" if seconds < 86400 else f"{int(seconds // 86400)} d"


@dataclass
class Step:
    id: str
    line: str
    text: str
    started: float
    ended: float | None = None
    status: str = "active"  # active | done | failed

    def seconds(self) -> float:
        return (self.ended or self.started) - self.started


@dataclass
class Task:
    run: str  # "<session>/<task id>": the brain numbers tasks from 1 in every session
    title: str
    mode: str
    started: float
    state: str = "active"  # queued | active | done | stopped
    ended: float | None = None
    steps: list[Step] = field(default_factory=list)
    id: str = field(default_factory=lambda: uuid.uuid4().hex)

    @property
    def landed(self) -> bool:
        return self.state == "done"

    @property
    def running(self) -> bool:
        return self.state in ("active", "queued")

    def seconds(self, now: float) -> float:
        return (self.ended or now) - self.started


@dataclass
class Confirm:
    id: str
    summary: str
    seconds: float
    shown: float

    def remaining(self, now: float) -> float:
        return max(0.0, self.seconds - (now - self.shown))


class Model:
    def __init__(self, tasks: list[Task] | None = None):
        self.tasks = tasks or []
        self.status = "off"  # off | connecting | connected | unreachable
        self.problem = ""  # why the brain is not there
        self.recipients: list[str] = []
        self.consent_needed = False
        self.opening = False  # waiting on the desktop's screen-share dialog
        self.listening = False  # the microphone is open
        self.state = "idle"
        self.error = ""
        self.answer = ""
        self.answer_is_problem = False
        self.confirm: Confirm | None = None
        self.point: tuple[float, float] | None = None
        self.session = ""
        self.mode = "dry-run"
        self._reset_at: float | None = None

    # ---- what the windows read

    @property
    def current(self) -> Task | None:
        return next((t for t in self.tasks if t.state == "active"), None)

    @property
    def shown(self) -> str:
        """The companion's state. The brain says "Listening" between tasks
        too; only an open microphone shows as listening."""
        return "listening" if self.listening and self.state in ("idle", "done", "error") else self.state

    def word(self) -> str:
        return self.error if self.shown == "error" and self.error else WORDS[self.shown]

    def headline(self) -> str:
        if self.status != "connected":
            return {"off": "Not connected", "connecting": "Connecting", "unreachable": "Not reachable"}[self.status]
        return WORDS[self.shown]

    def sending(self, app: str = "") -> str:
        """What leaves, and to whom. `app`: the only app shared, if one is bound."""
        what = f"Shares only {app} while it works" if app else "Shares your screen while it works"
        if not self.recipients:
            return f"{what}. Everything stays on this computer"
        return f"{what}, with {', '.join(self.recipients)}"

    def may_approve(self, confirm_id: str, now: float) -> bool:
        c = self.confirm
        return c is not None and c.id == confirm_id and now - c.shown >= APPROVE_SETTLE and c.remaining(now) > 0

    # ---- what happened

    def asked(self) -> None:
        self.answer, self.answer_is_problem, self.error = "", False, ""
        self._set("thinking")

    def lost(self, why: str, now: float) -> None:
        """The client or the brain ended: nothing runs any more."""
        self.status, self.problem, self.opening = "unreachable", why, False
        self._end_running(now)
        self._set("idle")

    def tick(self, now: float) -> bool:
        """Time passing: True when something changed."""
        changed = False
        if self.confirm and self.confirm.remaining(now) <= 0:
            self.confirm = None  # no answer is a no, and the brain times out the same
            changed = True
        if self._reset_at is not None and now >= self._reset_at:
            self._set("idle")
            changed = True
        return changed

    def apply(self, event: dict, now: float) -> None:
        handler = getattr(self, f"_on_{event.get('event')}", None)
        if handler:
            handler(event, now)

    def _set(self, state: str, until: float | None = None) -> None:
        self.state, self._reset_at = state, until
        if state != "waiting":
            self.confirm = None

    def _on_ready(self, e: dict, now: float) -> None:
        self.status, self.problem = "connected", ""
        self.recipients = list(e.get("recipients") or [])
        self.consent_needed = bool(e.get("consent_needed"))

    def _on_consent(self, e: dict, now: float) -> None:
        self.consent_needed = not e.get("accepted")

    def _on_opening(self, e: dict, now: float) -> None:
        self.opening = True

    def _on_session(self, e: dict, now: float) -> None:
        self.opening = False
        self.session, self.mode = str(e.get("session")), str(e.get("mode"))

    def _on_label(self, e: dict, now: float) -> None:
        state = LABELS.get(str(e.get("label")))
        if state == "paused" and self.current is None:
            state = None  # the brain's word after a stop: nothing is left to resume
        if state:
            self._set(state)
        elif self.state in ("thinking", "working", "waiting", "paused") and self.current is None:
            self._set("idle")

    def _on_say(self, e: dict, now: float) -> None:
        self.answer, self.answer_is_problem = str(e.get("text", "")), False

    def _on_error(self, e: dict, now: float) -> None:
        self.opening = False
        self.answer, self.answer_is_problem = str(e.get("message", "")), True
        self.error = fit(self.answer)
        self._set("error", now + DONE_SHOWN)

    def _on_confirm(self, e: dict, now: float) -> None:
        self._set("waiting")
        self.confirm = Confirm(str(e["id"]), str(e.get("summary", "")), float(e.get("seconds") or 60), now)

    def _on_confirmed(self, e: dict, now: float) -> None:
        if self.confirm and self.confirm.id == e.get("id"):
            self._set("working" if e.get("approved") else "idle")

    def _on_command(self, e: dict, now: float) -> None:
        point = e.get("point")
        if point:
            self.point = (float(point[0]), float(point[1]))
        task = self.current
        if task and str(e["line"]).split(" ", 1)[0] not in SILENT:
            text = describe(str(e["line"]), acted=False)
            task.steps.append(Step(str(e["id"]), str(e["line"]), text, now))

    def _on_result(self, e: dict, now: float) -> None:
        # Command ids restart in every session: only this session's tasks.
        mine = (s for t in self.tasks if t.run.startswith(f"{self.session}/") for s in t.steps)
        step = next((s for s in mine if s.id == e.get("id")), None)
        if step is None:
            return
        step.ended = now
        step.status = "done" if e.get("ok") else "failed"
        if e.get("ok"):
            step.text = describe(step.line, acted=self.mode == "background")

    def _on_task(self, e: dict, now: float) -> None:
        run = f"{self.session}/{e['id']}"
        task = next((t for t in self.tasks if t.run == run), None)
        if task is None:
            task = Task(run, str(e.get("title", "")), self.mode, now)
            self.tasks.insert(0, task)
            del self.tasks[HISTORY:]
        was_running = task.running
        task.state, task.title = str(e.get("state")), str(e.get("title", ""))
        if task.running:
            return
        task.ended = task.ended or now
        if was_running and self.current is None:
            self._set("done" if task.landed else "idle", now + DONE_SHOWN if task.landed else None)

    def _on_stopped(self, e: dict, now: float) -> None:
        self._end_running(now)
        self._set("idle")

    def _on_closed(self, e: dict, now: float) -> None:
        self.lost(str(e.get("message", "The session ended.")), now)

    def _end_running(self, now: float) -> None:
        for t in self.tasks:
            if t.running:
                t.state, t.ended = "stopped", now
            for s in t.steps:
                if s.status == "active":
                    s.status, s.ended = "failed", now


def fit(text: str, limit: int = 40) -> str:
    """A few plain words for the pill, never cut mid-word."""
    text = text.strip().splitlines()[0] if text.strip() else "Something went wrong"
    if len(text) <= limit:
        return text
    return text[: limit - 1].rsplit(" ", 1)[0].rstrip(" ,.;:") + "\u2026"


def dump(tasks: list[Task]) -> list[dict]:
    return [asdict(t) for t in tasks if not t.running][:HISTORY]


def load(rows: object) -> list[Task]:
    """Saved history. A row an older or newer version wrote differently is
    skipped, so one bad row never costs the rest."""
    out = []
    for row in rows if isinstance(rows, list) else []:
        try:
            steps = [Step(**s) for s in row.pop("steps", [])]
            out.append(Task(**row, steps=steps))
        except (TypeError, AttributeError):
            continue
    return out
