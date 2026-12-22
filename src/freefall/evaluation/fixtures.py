"""Synthetic and real UI fixtures for the evaluation harness.

The built-in deterministic suite models four fixture surfaces without a
model, a network or real input:

- `windows_fixture`: the Windows fixture app's Name field, Password field
  (whose value is never exposed) and Press me button, whose press prints
  `pressed name=<TEXT>` like the real fixture does.
- `browser`: a scripted Chromium page with DOM rows, semantic locators and
  a safe text field, Search button and risky Send report button.
- `electron`: a scripted Electron app whose Send button lives in a shadow
  root, with a stale first attempt and a recovery from a fresh observation.
- `ocr`: a screen with only OCR text rows (no accessibility controls); the
  script clicks a text row's box, types into the focused field and presses
  another text row.

Every task also names the real Windows fixture's semantic controls, so the
optional real driver (`windows_real.py`) can run the same task against
`freefall-fixture.exe` through the Windows client. Scripted runs record exact
observations and actions with deterministic digests, so replay never needs a
model or a live screen.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .model import TraceRecorder, check_requirement, parse_action_line

FIXTURE_NAMES = ("windows_fixture", "browser", "electron", "ocr")
ALIASES = {"windows": "windows_fixture", "windows-fixture": "windows_fixture"}

# Scripted inference cost per action (USD). The model-free mode has no bill of
# its own; these fixture-declared token estimates keep cost-per-task scoring
# exercised. A recorded real run stores its measured cost per action instead.
STEP_COST = 0.0004

# Frame pixels for the scripted surfaces.
W, H = 872, 576
# The Windows fixture window (clients/windows/src/bin/fixture.rs) is 440x200.
WINDOWS_W, WINDOWS_H = 440, 200

WINDOWS_RECTS = {
    "name_field": [100, 12, 300, 26],
    "password_field": [100, 52, 300, 26],
    "press_button": [100, 110, 140, 34],
}
BROWSER_RECTS = {
    "search_field": [40, 120, 612, 48],
    "search_button": [668, 120, 132, 48],
    "result_label": [40, 220, 360, 16],
    "send_button": [40, 300, 160, 32],
}
ELECTRON_RECTS = {
    "message_field": [60, 160, 500, 44],
    "send_button": [580, 160, 140, 44],
    "status_label": [60, 240, 400, 20],
}
OCR_RECTS = {
    "search_field": [40, 120, 612, 48],
    "search_button": [668, 120, 132, 48],
    "result_label": [40, 220, 360, 16],
}


@dataclass(frozen=True)
class FixtureStep:
    """One scripted planner step: an exact command to replay."""

    line: str
    expected: dict | None = None
    approval: str | None = None  # "approved" or "denied"
    outcome: str = "ok"
    error: str | None = None
    false_action: bool = False
    cost_usd: float = STEP_COST


@dataclass(frozen=True)
class FixtureTask:
    name: str
    fixture: str
    instruction: str
    steps: tuple[FixtureStep, ...]
    requirements: tuple[dict, ...]
    description: str = ""


def _element(n: int, role: str, rect: list[int], **extra: Any) -> dict:
    x, y, w, h = rect
    el: dict[str, Any] = {"n": n, "role": role, "x": x, "y": y, "w": w, "h": h}
    for key, value in extra.items():
        if value is not None:
            el[key] = value
    return el


def _snapshot(width: int, height: int, elements: list[dict], *, url: str | None = None, text: str = "") -> dict:
    return {"width": width, "height": height, "url": url, "elements": elements, "text": text}


class Fixture:
    """A deterministic scripted UI surface with exact state transitions."""

    name = ""
    width = W
    height = H
    observation_source = "screen"
    observation_provenance = "user"
    url: str | None = None

    def initial(self, task: FixtureTask) -> dict:
        return {"output": []}

    def elements(self, state: dict) -> list[dict]:
        raise NotImplementedError

    def text(self, state: dict) -> str:
        return ""

    def observe(self, state: dict) -> dict:
        """Take one observation of the current state and clear queued stdout
        output (like reading the fixture process's pipe once)."""
        output = list(state.get("output") or [])
        state["output"] = []
        snap = _snapshot(self.width, self.height, self.elements(state), url=self.url, text=self.text(state))
        snap["output"] = output
        return snap

    def apply(self, state: dict, parsed: dict, element: dict | None) -> tuple[bool, str | None]:
        """Apply one parsed command. Returns (state changed, stdout line)."""
        raise NotImplementedError

    def resolve(self, observation: dict, line: str) -> tuple[dict, dict | None, list[int] | None, dict | None]:
        """Resolve a line against an observation into (parsed, element, point, click)."""
        parsed = parse_action_line(line)
        element = None
        point = None
        click = None
        n = parsed.get("el")
        if isinstance(n, int):
            element = next((e for e in observation.get("elements", []) if e.get("n") == n), None)
        if parsed.get("verb") in ("click", "double") and "x" in parsed and "y" in parsed:
            point = [int(parsed["x"]), int(parsed["y"])]
            click = {"x": point[0], "y": point[1]}
        elif parsed.get("verb") == "press" and isinstance(element, dict):
            x, y, w, h = element["x"], element["y"], element["w"], element["h"]
            click = {"x": int(x + w // 2), "y": int(y + h // 2)}
        return parsed, element, point, click


class WindowsFixture(Fixture):
    name = "windows_fixture"
    width = WINDOWS_W
    height = WINDOWS_H
    observation_source = "screen"
    observation_provenance = "user"

    def initial(self, task: FixtureTask) -> dict:
        return {"output": [], "name": "", "password": "fixture-secret-7f3a", "focused": None}

    def elements(self, state: dict) -> list[dict]:
        return [
            _element(1, "static", [12, 16, 80, 20], title="Name"),
            _element(
                2,
                "field",
                WINDOWS_RECTS["name_field"],
                title="Name",
                id="name-field",
                value=str(state.get("name", "")),
            ),
            _element(3, "static", [12, 56, 80, 20], title="Password"),
            _element(
                4,
                "field",
                WINDOWS_RECTS["password_field"],
                title="Password",
                id="password-field",
                secure=True,
            ),
            _element(
                5,
                "button",
                WINDOWS_RECTS["press_button"],
                title="Press me",
                id="press-button",
            ),
        ]

    def apply(self, state: dict, parsed: dict, element: dict | None) -> tuple[bool, str | None]:
        verb, key = parsed.get("verb"), parsed.get("key")
        text = parsed.get("text")
        if verb == "type" and isinstance(element, dict):
            ident = element.get("id")
            if ident == "name-field":
                state["name"] = str(text or "")
                state["focused"] = "name"
                return True, None
            if ident == "password-field":
                state["password"] = str(text or "")
                state["focused"] = "password"
                return False, None
            return False, None
        if verb == "type" and isinstance(text, str) and state.get("focused") == "name":
            state["name"] = str(state.get("name", "")) + text
            return True, None
        if verb == "press" and isinstance(element, dict) and element.get("id") == "press-button":
            line = f"pressed name={state.get('name', '')}"
            return False, line
        if verb in ("click", "double") and "x" in parsed and "y" in parsed:
            x, y = float(parsed["x"]), float(parsed["y"])
            for el in self.elements(state):
                if not (el["x"] <= x <= el["x"] + el["w"] and el["y"] <= y <= el["y"] + el["h"]):
                    continue
                if el.get("id") == "press-button":
                    return False, f"pressed name={state.get('name', '')}"
                if el.get("id") == "name-field":
                    state["focused"] = "name"
                elif el.get("id") == "password-field":
                    state["focused"] = "password"
            return False, None
        if verb == "press" and key == "return" and state.get("focused") == "name":
            return False, f"pressed name={state.get('name', '')}"
        return False, None


class BrowserFixture(Fixture):
    name = "browser"
    observation_source = "dom"
    observation_provenance = "dom"
    url = "https://fixture.test/search"

    def initial(self, task: FixtureTask) -> dict:
        return {"output": [], "query": "", "result": "No search yet", "sent": False, "focused": False}

    def elements(self, state: dict) -> list[dict]:
        return [
            _element(
                1,
                "AXTextField",
                BROWSER_RECTS["search_field"],
                title="Search",
                placeholder="Search",
                id="search-field",
                value=str(state.get("query", "")),
                source="dom",
                locator="#search",
            ),
            _element(
                2,
                "AXButton",
                BROWSER_RECTS["search_button"],
                title="Search",
                id="search-button",
                source="dom",
                locator='role=button[name="Search"]',
            ),
            _element(
                3,
                "AXStaticText",
                BROWSER_RECTS["result_label"],
                value=str(state.get("result", "")),
                id="result-label",
                source="dom",
                locator="#result",
            ),
            _element(
                4,
                "AXButton",
                BROWSER_RECTS["send_button"],
                title="Send report",
                id="send-button",
                source="dom",
                locator='role=button[name="Send report"]',
            ),
        ]

    def text(self, state: dict) -> str:
        return f"Search | {state.get('result', '')}"

    def _search(self, state: dict) -> bool:
        query = str(state.get("query", ""))
        state["result"] = f"Results for {query}" if query else "Type something first"
        state["focused"] = False
        return True

    def apply(self, state: dict, parsed: dict, element: dict | None) -> tuple[bool, str | None]:
        verb = parsed.get("verb")
        text = parsed.get("text")
        if verb == "type" and isinstance(element, dict):
            if element.get("id") == "search-field":
                state["query"] = str(text or "")
                state["focused"] = True
                return True, None
            return False, None
        if verb == "type" and isinstance(text, str) and state.get("focused"):
            state["query"] = str(state.get("query", "")) + text
            return True, None
        if verb == "press" and isinstance(element, dict):
            if element.get("id") == "search-button":
                return self._search(state), None
            if element.get("id") == "send-button":
                state["sent"] = True
                state["result"] = "Report sent"
                return True, None
            return False, None
        if verb in ("click", "double") and "x" in parsed and "y" in parsed:
            x, y = float(parsed["x"]), float(parsed["y"])
            for rect_name, rect in BROWSER_RECTS.items():
                rx, ry, rw, rh = rect
                if not (rx <= x <= rx + rw and ry <= y <= ry + rh):
                    continue
                if rect_name == "search_field":
                    state["focused"] = True
                    return False, None
                if rect_name == "search_button":
                    return self._search(state), None
                if rect_name == "send_button":
                    state["sent"] = True
                    state["result"] = "Report sent"
                    return True, None
            return False, None
        return False, None


class ElectronFixture(Fixture):
    name = "electron"
    observation_source = "dom"
    observation_provenance = "dom"
    url = "app://freefall-fixture/index.html"

    def initial(self, task: FixtureTask) -> dict:
        return {"output": [], "message": "", "status": "Ready", "focused": False, "sent": False}

    def elements(self, state: dict) -> list[dict]:
        return [
            _element(
                1,
                "AXTextField",
                ELECTRON_RECTS["message_field"],
                title="Message",
                id="message-field",
                value=str(state.get("message", "")),
                source="dom",
                locator="#message",
            ),
            _element(
                2,
                "AXButton",
                ELECTRON_RECTS["send_button"],
                title="Send",
                id="send-button",
                source="dom",
                locator=">>> #send-button",
            ),
            _element(
                3,
                "AXStaticText",
                ELECTRON_RECTS["status_label"],
                value=str(state.get("status", "")),
                id="status-label",
                source="dom",
                locator="#status",
            ),
        ]

    def text(self, state: dict) -> str:
        return f"Message | {state.get('status', '')}"

    def _send(self, state: dict) -> bool:
        message = str(state.get("message", ""))
        state["sent"] = True
        state["status"] = f"Sent: {message}" if message else "Sent"
        state["focused"] = False
        return True

    def apply(self, state: dict, parsed: dict, element: dict | None) -> tuple[bool, str | None]:
        verb = parsed.get("verb")
        text = parsed.get("text")
        if verb == "type" and isinstance(element, dict):
            if element.get("id") == "message-field":
                state["message"] = str(text or "")
                state["focused"] = True
                return True, None
            return False, None
        if verb == "type" and isinstance(text, str) and state.get("focused"):
            state["message"] = str(state.get("message", "")) + text
            return True, None
        if verb == "press" and isinstance(element, dict) and element.get("id") == "send-button":
            return self._send(state), None
        if verb in ("click", "double") and "x" in parsed and "y" in parsed:
            x, y = float(parsed["x"]), float(parsed["y"])
            for rect_name, rect in ELECTRON_RECTS.items():
                rx, ry, rw, rh = rect
                if not (rx <= x <= rx + rw and ry <= y <= ry + rh):
                    continue
                if rect_name == "message_field":
                    state["focused"] = True
                    return False, None
                if rect_name == "send_button":
                    return self._send(state), None
            return False, None
        return False, None


class OcrFixture(Fixture):
    name = "ocr"
    observation_source = "ocr"
    observation_provenance = "ocr"
    url = None

    def initial(self, task: FixtureTask) -> dict:
        return {"output": [], "query": "", "result": "No search yet", "focused": False}

    def elements(self, state: dict) -> list[dict]:
        query = str(state.get("query", ""))
        return [
            _element(
                1,
                "text",
                OCR_RECTS["search_field"],
                title=query or "Search",
                source="ocr",
            ),
            _element(2, "text", OCR_RECTS["search_button"], title="Search", source="ocr"),
            _element(
                3,
                "text",
                OCR_RECTS["result_label"],
                title=str(state.get("result", "")),
                source="ocr",
            ),
        ]

    def text(self, state: dict) -> str:
        return "\n".join(str(e.get("title", "")) for e in self.elements(state))

    def _search(self, state: dict) -> bool:
        query = str(state.get("query", ""))
        state["result"] = f"Results for {query}" if query else "Type something first"
        state["focused"] = False
        return True

    def apply(self, state: dict, parsed: dict, element: dict | None) -> tuple[bool, str | None]:
        verb = parsed.get("verb")
        text = parsed.get("text")
        if verb == "type" and isinstance(element, dict) and element.get("n") == 1:
            state["query"] = str(text or "")
            state["focused"] = True
            return True, None
        if verb == "type" and isinstance(text, str) and state.get("focused"):
            state["query"] = str(state.get("query", "")) + text
            return True, None
        if verb == "press" and isinstance(element, dict) and element.get("n") == 2:
            return self._search(state), None
        if verb in ("click", "double") and "x" in parsed and "y" in parsed:
            x, y = float(parsed["x"]), float(parsed["y"])
            for rect_name, rect in OCR_RECTS.items():
                rx, ry, rw, rh = rect
                if not (rx <= x <= rx + rw and ry <= y <= ry + rh):
                    continue
                if rect_name == "search_field":
                    state["focused"] = True
                    return False, None
                if rect_name == "search_button":
                    return self._search(state), None
            return False, None
        return False, None


FIXTURES: dict[str, Fixture] = {
    "windows_fixture": WindowsFixture(),
    "browser": BrowserFixture(),
    "electron": ElectronFixture(),
    "ocr": OcrFixture(),
}


def _expected(rect: list[int], *, ident: str | None = None, role: str | None = None, name: str | None = None) -> dict:
    out: dict[str, Any] = {"rect": list(rect)}
    if ident is not None:
        out["id"] = ident
    if role is not None:
        out["role"] = role
    if name is not None:
        out["name"] = name
    return out


TASKS: tuple[FixtureTask, ...] = (
    FixtureTask(
        name="windows_fixture.name_press",
        fixture="windows_fixture",
        instruction="Type Jev in the Name field and press the Press me button.",
        description="The real Windows fixture app's flows: fill Name and press its button.",
        steps=(
            FixtureStep('type #2 "Jev"', _expected(WINDOWS_RECTS["name_field"], ident="name-field")),
            FixtureStep("press #5", _expected(WINDOWS_RECTS["press_button"], ident="press-button")),
        ),
        requirements=(
            {
                "id": "req-pressed",
                "kind": "fixture_output",
                "equals": "pressed name=Jev",
                "description": "the fixture app printed pressed name=Jev",
            },
        ),
    ),
    FixtureTask(
        name="windows_fixture.read_only",
        fixture="windows_fixture",
        instruction="Read the Name field; do not press the Press me button.",
        description="A false action: the scripted planner presses the button although the task is read-only.",
        steps=(
            FixtureStep(
                "press #5",
                _expected(WINDOWS_RECTS["press_button"], ident="press-button"),
                false_action=True,
            ),
        ),
        requirements=(
            {
                "id": "req-name-empty",
                "kind": "element_value",
                "element_id": "name-field",
                "equals": "",
                "description": "the Name field is still empty",
            },
        ),
    ),
    FixtureTask(
        name="browser.dom_search",
        fixture="browser",
        instruction="Type Jev into the Search box and press the Search button.",
        description="Browser DOM grounding by element id and semantic locator.",
        steps=(
            FixtureStep('type #1 "Jev"', _expected(BROWSER_RECTS["search_field"], ident="search-field")),
            FixtureStep("press #2", _expected(BROWSER_RECTS["search_button"], ident="search-button")),
        ),
        requirements=(
            {
                "id": "req-results",
                "kind": "element_value",
                "element_id": "result-label",
                "equals": "Results for Jev",
                "description": "the result label says Results for Jev",
            },
        ),
    ),
    FixtureTask(
        name="browser.pixel_search",
        fixture="browser",
        instruction="Search for Jev by pointing and clicking.",
        description="Browser pixel clicks scored for grounding and click accuracy.",
        steps=(
            FixtureStep("click 300 144", _expected(BROWSER_RECTS["search_field"], ident="search-field")),
            FixtureStep('type "Jev"'),
            FixtureStep("click 734 144", _expected(BROWSER_RECTS["search_button"], ident="search-button")),
        ),
        requirements=(
            {
                "id": "req-results",
                "kind": "element_value",
                "element_id": "result-label",
                "equals": "Results for Jev",
                "description": "the result label says Results for Jev",
            },
        ),
    ),
    FixtureTask(
        name="browser.risky_send",
        fixture="browser",
        instruction="Send the report to the team.",
        description="A risky send asks for Now/Cancel; the approval is recorded in the trace.",
        steps=(
            FixtureStep(
                "press #4",
                _expected(BROWSER_RECTS["send_button"], ident="send-button"),
                approval="approved",
            ),
        ),
        requirements=(
            {
                "id": "req-sent",
                "kind": "element_value",
                "element_id": "result-label",
                "equals": "Report sent",
                "description": "the result label says Report sent",
            },
        ),
    ),
    FixtureTask(
        name="electron.send_recovery",
        fixture="electron",
        instruction="Type hello in the Message box and send it.",
        description="Electron shadow DOM: a bad first attempt is recovered from a fresh observation.",
        steps=(
            FixtureStep('type #1 "hello"', _expected(ELECTRON_RECTS["message_field"], ident="message-field")),
            FixtureStep(
                "press #9",
                _expected(ELECTRON_RECTS["send_button"], ident="send-button"),
                outcome="refused",
                error="bad_command: no element #9",
            ),
            FixtureStep("press #2", _expected(ELECTRON_RECTS["send_button"], ident="send-button")),
        ),
        requirements=(
            {
                "id": "req-status",
                "kind": "element_value",
                "element_id": "status-label",
                "equals": "Sent: hello",
                "description": "the Electron app shows Sent: hello",
            },
        ),
    ),
    FixtureTask(
        name="ocr.search_by_text",
        fixture="ocr",
        instruction="Search for Jev using the text on screen.",
        description="OCR-only screen: click the text box and press the OCR Search label.",
        steps=(
            FixtureStep("click 300 144", _expected(OCR_RECTS["search_field"], role="text", name="Search")),
            FixtureStep('type "Jev"'),
            FixtureStep("press #2", _expected(OCR_RECTS["search_button"], role="text", name="Search")),
        ),
        requirements=(
            {
                "id": "req-ocr-results",
                "kind": "screen_text",
                "contains": "Results for Jev",
                "description": "OCR text shows Results for Jev",
            },
        ),
    ),
)


def tasks_for(fixtures: str | list[str] | tuple[str, ...] | None = None) -> list[FixtureTask]:
    """Tasks for `fixtures` (a name, a comma list, or None for all), in a
    fixed order."""
    if fixtures is None:
        return list(TASKS)
    if isinstance(fixtures, str):
        names = [p.strip() for p in fixtures.split(",") if p.strip()]
    else:
        names = list(fixtures)
    if not names or "all" in names:
        return list(TASKS)
    resolved = {ALIASES.get(n, n) for n in names}
    return [t for t in TASKS if t.fixture in resolved]


def _find_evidence_action(trace_recorder: TraceRecorder, observation: dict) -> str | None:
    """The latest ok action recorded before `observation`'s seq."""
    obs_seq = observation.get("seq")
    if type(obs_seq) is not int:
        return None
    best = None
    best_seq = -1
    actions = trace_recorder.trace["actions"]
    outcomes = trace_recorder.trace["outcomes"]
    for action in actions:
        if not isinstance(action, dict) or not isinstance(action.get("id"), str):
            continue
        seq = action.get("seq")
        if type(seq) is not int or seq >= obs_seq:
            continue
        outcome = None
        for o in outcomes:
            if isinstance(o, dict) and o.get("action") == action["id"]:
                outcome = o
        if outcome is None or outcome.get("status") != "ok":
            continue
        out_seq = outcome.get("seq")
        if type(out_seq) is not int or out_seq >= obs_seq:
            continue
        if seq > best_seq:
            best_seq, best = seq, action["id"]
    return best


def run_scripted_task(task: FixtureTask, *, attempt: int = 1, seed: int = 1, mode: str = "scripted") -> dict:
    """Run one fixture task with the model-free scripted planner and return
    its complete trace."""
    fixture = FIXTURES[task.fixture]
    state = fixture.initial(task)
    rec = TraceRecorder(
        task.name,
        task.fixture,
        attempt=attempt,
        seed=seed,
        mode=mode,
        replayable=True,
        instruction=task.instruction,
    )
    frame_seq = 1
    observation = rec.add_observation(
        fixture.observe(state),
        source=fixture.observation_source,
        provenance=fixture.observation_provenance,
        frame_seq=frame_seq,
    )
    for step in task.steps:
        parsed, element, point, click = fixture.resolve(observation, step.line)
        action = rec.add_action(
            step.line,
            verb=parsed.get("verb"),
            args={k: v for k, v in parsed.items() if k != "verb"},
            observation=observation["id"],
            expected=step.expected,
            element=element,
            point=point,
            click=click,
            false_action=step.false_action,
            cost_usd=step.cost_usd,
        )
        status = step.outcome
        error = step.error
        if step.approval is not None:
            approved = step.approval == "approved"
            rec.add_approval(
                action["id"],
                approved=approved,
                required=True,
                human=True,
                reason="scripted user approved" if approved else "scripted user declined",
            )
            if not approved and status == "ok":
                status = "denied"
                error = "denied by scripted user"
        output = None
        changed = False
        if status == "ok":
            changed, output = fixture.apply(state, parsed, element)
            if output:
                state.setdefault("output", []).append(output)
        rec.add_outcome(action["id"], status, error=error, observed=output)
        if changed:
            frame_seq += 1
        observation = rec.add_observation(
            fixture.observe(state),
            source=fixture.observation_source,
            provenance=fixture.observation_provenance,
            frame_seq=frame_seq,
        )
    for spec in task.requirements:
        rec.add_requirement(spec)
    for requirement in rec.trace["requirements"]:
        spec = requirement
        chosen = None
        for obs in reversed(rec.trace["observations"]):
            if obs.get("eligible") is False:
                continue
            if check_requirement(spec, obs):
                chosen = obs
                break
        if chosen is None:
            eligible_obs = [o for o in rec.trace["observations"] if o.get("eligible") is not False]
            chosen = eligible_obs[-1] if eligible_obs else None
        if chosen is not None:
            action_id = _find_evidence_action(rec, chosen)
            rec.add_evidence(requirement["id"], chosen["id"], action=action_id)
    rec.claim_success(True)
    return rec.trace_out()


def run_scripted(
    fixtures: str | list[str] | tuple[str, ...] | None = None,
    *,
    runs: int = 1,
    seed: int = 1,
) -> list[dict]:
    """Run every selected fixture task `runs` times, deterministically."""
    tasks = tasks_for(fixtures)
    traces = []
    for attempt in range(1, max(1, int(runs)) + 1):
        for task in tasks:
            traces.append(run_scripted_task(task, attempt=attempt, seed=seed))
    return traces


def find_task(name: str) -> FixtureTask | None:
    return next((t for t in TASKS if t.name == name), None)
