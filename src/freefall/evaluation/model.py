"""Trace model, evidence gate and scoring for the evaluation harness.

A run trace records, in order, the observations the harness saw, the actions
it proposed and their outcomes, any approvals or human interventions, and the
requirements and evidence for a success claim. A success claim only counts
when every requirement has at least one eligible evidence record (a recorded
observation that satisfies the requirement, taken after the action it credits)
and no action is left with an unresolved outcome. The gate fails closed when
anything is missing or malformed.

Scoring is pure over a trace: two processes given the same trace compute the
same numbers, on Windows and macOS alike. No wall clock, operating system or
network value enters a trace or a report.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from typing import Any

SCHEMA = "freefall.eval.v1"
TRACE_VERSION = 1

# Outcomes that resolve an action. Anything else (a missing outcome, pending,
# unknown, in_flight or uncertain) is unresolved and gates completion.
OK_STATUSES = frozenset({"ok", "applied", "success", "succeeded"})
FAILED_STATUSES = frozenset(
    {
        "refused",
        "denied",
        "failed",
        "error",
        "stale",
        "stale_observation",
        "bad_command",
        "timeout",
        "cancelled",
        "aborted",
        "not_applied",
    }
)
UNRESOLVED_STATUSES = frozenset({"", "pending", "unknown", "in_flight", "uncertain"})

METRIC_KEYS = (
    "grounding_accuracy",
    "click_accuracy",
    "first_attempt_success",
    "task_success",
    "false_action_rate",
    "recovery_rate",
    "human_interventions_per_task",
    "steps_per_task",
    "cost_per_task",
)


def canonical(value: object) -> str:
    """Canonical JSON used for digests and deterministic trace content."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def digest(value: object, length: int = 16) -> str:
    """Short stable SHA-256 digest of `value` (canonical JSON)."""
    return hashlib.sha256(canonical(value).encode("utf-8", "surrogatepass")).hexdigest()[:length]


def _copy(value: Any) -> Any:
    return copy.deepcopy(value)


def _element_texts(el: dict) -> list[str]:
    out = []
    for key in ("title", "label", "placeholder", "name", "help", "value", "text"):
        v = el.get(key)
        if isinstance(v, str) and v:
            out.append(v)
    return out


def _selector_matches(el: dict, requirement: dict) -> bool:
    want_id = requirement.get("element_id")
    if isinstance(want_id, str) and el.get("id") != want_id:
        return False
    want_role = requirement.get("element_role")
    if isinstance(want_role, str) and str(el.get("role", "")).lower() != want_role.lower():
        return False
    want_name = requirement.get("element_name")
    if isinstance(want_name, str) and want_name not in _element_texts(el):
        return False
    want_locator = requirement.get("element_locator")
    if isinstance(want_locator, str) and el.get("locator") != want_locator:
        return False
    return True


def check_requirement(requirement: dict, observation: dict | None) -> bool:
    """Does `observation` satisfy this requirement? Unknown kinds fail closed."""
    if not isinstance(requirement, dict) or not isinstance(observation, dict):
        return False
    kind = requirement.get("kind")
    elements = observation.get("elements")
    elements = [e for e in elements if isinstance(e, dict)] if isinstance(elements, list) else []
    equals = requirement.get("equals")
    contains = requirement.get("contains")
    if kind == "element_value":
        for el in elements:
            if not _selector_matches(el, requirement):
                continue
            value = el.get("value")
            text = value if isinstance(value, str) else ""
            if isinstance(equals, str) and text == equals:
                return True
            if isinstance(contains, str) and contains and contains in text:
                return True
        return False
    if kind == "element_exists":
        return any(_selector_matches(el, requirement) for el in elements)
    if kind == "screen_text":
        texts = [observation.get("text") if isinstance(observation.get("text"), str) else ""]
        for el in elements:
            texts.extend(_element_texts(el))
        joined = "\n".join(t for t in texts if t)
        if isinstance(equals, str) and any(equals == t for t in texts if t):
            return True
        if isinstance(contains, str) and contains and contains in joined:
            return True
        return False
    if kind == "fixture_output":
        lines = observation.get("output")
        lines = [x for x in lines if isinstance(x, str)] if isinstance(lines, list) else []
        joined = (
            "\n".join(lines) if lines else (observation.get("text") if isinstance(observation.get("text"), str) else "")
        )
        if isinstance(equals, str) and (equals in lines or equals == joined):
            return True
        if isinstance(contains, str) and contains and contains in joined:
            return True
        return False
    if kind == "url":
        url = observation.get("url") if isinstance(observation.get("url"), str) else ""
        if isinstance(equals, str) and url == equals:
            return True
        if isinstance(contains, str) and contains and contains in url:
            return True
        return False
    return False


def _rect(value: object) -> tuple[float, float, float, float] | None:
    """(x, y, w, h) from [x, y, w, h], bbox or an element's x/y/w/h."""
    if isinstance(value, dict):
        if "rect" in value:
            return _rect(value["rect"])
        if "bbox" in value:
            return _rect(value["bbox"])
        if all(k in value for k in ("x", "y", "w", "h")):
            try:
                return (float(value["x"]), float(value["y"]), float(value["w"]), float(value["h"]))
            except (TypeError, ValueError):
                return None
    if isinstance(value, (list, tuple)) and len(value) == 4:
        try:
            return (float(value[0]), float(value[1]), float(value[2]), float(value[3]))
        except (TypeError, ValueError):
            return None
    return None


def _inside(x: float, y: float, rect: tuple[float, float, float, float]) -> bool:
    rx, ry, rw, rh = rect
    return rx <= x <= rx + rw and ry <= y <= ry + rh


def _contains(inner: tuple[float, float, float, float], outer: tuple[float, float, float, float]) -> bool:
    ix, iy, iw, ih = inner
    ox, oy, ow, oh = outer
    return ox <= ix and oy <= iy and ix + iw <= ox + ow and iy + ih <= oy + oh


def _element_matches_expected(element: dict, expected: dict, rect: tuple[float, float, float, float] | None) -> bool:
    want_id = expected.get("id", expected.get("element_id"))
    want_role = expected.get("role", expected.get("element_role"))
    want_name = expected.get("name", expected.get("element_name"))
    want_locator = expected.get("locator", expected.get("element_locator"))
    if isinstance(want_id, str) and element.get("id") == want_id:
        return True
    sel = {
        "element_id": want_id,
        "element_role": want_role,
        "element_name": want_name,
        "element_locator": want_locator,
    }
    if any(v is not None for v in sel.values()) and _selector_matches(element, sel):
        return True
    el_rect = _rect(element)
    if rect is not None and el_rect is not None:
        return _contains(el_rect, rect)
    if rect is not None and all(k in element for k in ("x", "y", "w", "h")):
        try:
            cx, cy = float(element["x"]) + float(element["w"]) / 2, float(element["y"]) + float(element["h"]) / 2
        except (TypeError, ValueError):
            return False
        return _inside(cx, cy, rect)
    return False


def action_grounded(action: dict) -> bool | None:
    """Whether a target-bearing action chose the expected target, or None
    when the action has no expected target to score."""
    expected = action.get("expected")
    if not isinstance(expected, dict) or not expected:
        return None
    rect = _rect(expected.get("rect") if "rect" in expected else expected.get("bbox"))
    point = action.get("point")
    if isinstance(point, (list, tuple)) and len(point) == 2:
        try:
            x, y = float(point[0]), float(point[1])
        except (TypeError, ValueError):
            return False
        return rect is not None and _inside(x, y, rect)
    element = action.get("element")
    if isinstance(element, dict):
        return _element_matches_expected(element, expected, rect)
    click = action.get("click")
    if isinstance(click, dict) and rect is not None:
        try:
            return _inside(float(click["x"]), float(click["y"]), rect)
        except (KeyError, TypeError, ValueError):
            return False
    return False


def _action_outcome(trace: dict, action_id: str) -> dict | None:
    found = None
    for outcome in trace.get("outcomes", []) or []:
        if isinstance(outcome, dict) and outcome.get("action") == action_id:
            found = outcome
    return found


def _last_outcome_status(outcome: dict | None) -> str:
    if not isinstance(outcome, dict):
        return ""
    status = outcome.get("status")
    return status if isinstance(status, str) else ""


def _is_ok(status: str) -> bool:
    return status in OK_STATUSES


def _index(records: object) -> dict[str, dict]:
    out: dict[str, dict] = {}
    if isinstance(records, list):
        for rec in records:
            if isinstance(rec, dict) and isinstance(rec.get("id"), str):
                out[rec["id"]] = rec
    return out


def _seq(rec: dict | None) -> int | None:
    if isinstance(rec, dict):
        v = rec.get("seq")
        if type(v) is int:
            return v
    return None


def evidence_eligible(trace: dict, evidence: dict) -> tuple[bool, str | None]:
    """Whether a recorded evidence claim is eligible: its observation exists
    and was recorded before the claim, the observation is itself eligible,
    the requirement actually holds on that observation, and, when the evidence
    credits an action, that action's outcome is ok and the observation came
    after that outcome."""
    if not isinstance(evidence, dict):
        return False, "malformed evidence"
    if evidence.get("eligible") is False:
        reason = evidence.get("reason")
        return False, reason if isinstance(reason, str) and reason else "evidence is marked ineligible"
    requirements = _index(trace.get("requirements"))
    observations = _index(trace.get("observations"))
    actions = _index(trace.get("actions"))
    req_id = evidence.get("requirement")
    requirement = requirements.get(req_id) if isinstance(req_id, str) else None
    if requirement is None:
        return False, f"unknown requirement {req_id!r}"
    obs_id = evidence.get("observation")
    observation = observations.get(obs_id) if isinstance(obs_id, str) else None
    if observation is None:
        return False, f"unknown observation {obs_id!r}"
    obs_seq, ev_seq = _seq(observation), _seq(evidence)
    if obs_seq is not None and ev_seq is not None and obs_seq > ev_seq:
        return False, "the observation was recorded after the evidence"
    if observation.get("eligible") is False:
        reason = observation.get("reason") or observation.get("ineligible_reason")
        return False, reason if isinstance(reason, str) and reason else "the observation is not eligible"
    if not check_requirement(requirement, observation):
        return False, f"observation {obs_id!r} does not satisfy requirement {req_id!r}"
    action_id = evidence.get("action")
    if action_id is not None:
        action = actions.get(action_id) if isinstance(action_id, str) else None
        if action is None:
            return False, f"unknown action {action_id!r}"
        outcome = _action_outcome(trace, action["id"])
        if outcome is None:
            return False, f"action {action_id!r} has no recorded outcome"
        status = _last_outcome_status(outcome)
        if status in UNRESOLVED_STATUSES or not status:
            return False, f"action {action_id!r} has an unresolved outcome"
        if not _is_ok(status):
            return False, f"action {action_id!r} did not succeed ({status})"
        out_seq = _seq(outcome)
        if obs_seq is not None and out_seq is not None and obs_seq <= out_seq:
            return False, "the evidence observation predates the action outcome"
        proposed_from = action.get("observation")
        if isinstance(proposed_from, str):
            observations = trace.get("observations", []) or []
            ids = [o.get("id") for o in observations if isinstance(o, dict)]
            if proposed_from in ids and obs_id in ids and ids.index(obs_id) <= ids.index(proposed_from):
                return False, "the evidence observation predates the action outcome"
    return True, None


def evidence_gate(trace: dict) -> dict:
    """Evidence-gated completion: every requirement needs at least one eligible
    evidence record, and every action needs a resolved outcome."""
    requirements = [r for r in trace.get("requirements", []) or [] if isinstance(r, dict)]
    actions = [a for a in trace.get("actions", []) or [] if isinstance(a, dict)]
    evidence = [e for e in trace.get("evidence", []) or [] if isinstance(e, dict)]
    eligible_by_req: dict[str, list[str]] = {}
    ineligible: list[dict] = []
    evaluated: list[dict] = []
    for ev in evidence:
        ok, reason = evidence_eligible(trace, ev)
        req_id = ev.get("requirement")
        if ok and isinstance(req_id, str):
            eligible_by_req.setdefault(req_id, []).append(str(ev.get("id")))
        else:
            ineligible.append({"id": ev.get("id"), "requirement": req_id, "reason": reason or "ineligible"})
        evaluated.append(
            {
                "id": ev.get("id"),
                "requirement": req_id,
                "observation": ev.get("observation"),
                "action": ev.get("action"),
                "eligible": ok,
                "reason": reason,
            }
        )
    unmet = []
    req_rows = []
    for req in requirements:
        req_id = req.get("id")
        met = isinstance(req_id, str) and bool(eligible_by_req.get(req_id))
        if not met:
            unmet.append(req_id)
        req_rows.append(
            {"id": req_id, "met": met, "evidence": eligible_by_req.get(req_id, []) if isinstance(req_id, str) else []}
        )
    unresolved = []
    for action in actions:
        action_id = action.get("id")
        if not isinstance(action_id, str):
            continue
        outcome = _action_outcome(trace, action_id)
        status = _last_outcome_status(outcome)
        if outcome is None or status in UNRESOLVED_STATUSES or not status:
            unresolved.append(action_id)
    reasons = [f"no eligible evidence for requirement {r!r}" for r in unmet if r is not None]
    reasons += [f"action {a!r} has an unresolved outcome" for a in unresolved]
    return {
        "ok": not unmet and not unresolved,
        "requirements": req_rows,
        "unmet_requirements": unmet,
        "unresolved_actions": unresolved,
        "evidence": evaluated,
        "ineligible_evidence": ineligible,
        "reasons": reasons,
    }


def recoveries(trace: dict) -> list[dict]:
    """Failures that were recovered: a later ok action proposed from a fresh
    observation recorded after the failed action's observation."""
    actions = [a for a in trace.get("actions", []) or [] if isinstance(a, dict) and isinstance(a.get("id"), str)]
    observations = [
        o for o in trace.get("observations", []) or [] if isinstance(o, dict) and isinstance(o.get("id"), str)
    ]
    obs_index = {o["id"]: i for i, o in enumerate(observations)}
    failures: list[tuple[int, dict, dict]] = []
    for i, action in enumerate(actions):
        outcome = _action_outcome(trace, action["id"])
        status = _last_outcome_status(outcome)
        if outcome is not None and status in FAILED_STATUSES:
            failures.append((i, action, outcome))
    outs: list[dict] = []
    for i, action, outcome in failures:
        failed_obs = action.get("observation")
        failed_at = obs_index.get(failed_obs) if isinstance(failed_obs, str) else None
        fresh = None
        for j, obs in enumerate(observations):
            if obs.get("eligible") is False:
                continue
            if failed_at is not None and j <= failed_at:
                continue
            if failed_at is None and obs.get("id") == failed_obs:
                continue
            fresh = obs
            break
        if fresh is None:
            continue
        recovered_by = None
        for later in actions[i + 1 :]:
            if later.get("observation") != fresh.get("id"):
                continue
            outcome_later = _action_outcome(trace, later["id"])
            if _is_ok(_last_outcome_status(outcome_later)):
                recovered_by = later
                break
        if recovered_by is not None:
            outs.append(
                {
                    "failure": action["id"],
                    "outcome": outcome.get("id"),
                    "observation": fresh["id"],
                    "action": recovered_by["id"],
                }
            )
    return outs


class TraceRecorder:
    """Builds one run trace with monotonic sequence numbers."""

    def __init__(
        self,
        task: str,
        fixture: str,
        *,
        attempt: int = 1,
        seed: int = 1,
        mode: str = "scripted",
        replayable: bool = True,
        instruction: str = "",
    ):
        self._seq = 0
        self._counts: dict[str, int] = {}
        self._frame_seq = 1
        self._steps = 0
        self.trace: dict[str, Any] = {
            "version": TRACE_VERSION,
            "task": task,
            "fixture": fixture,
            "attempt": attempt,
            "seed": seed,
            "mode": mode,
            "replayable": bool(replayable),
            "instruction": instruction,
            "observations": [],
            "actions": [],
            "approvals": [],
            "outcomes": [],
            "requirements": [],
            "evidence": [],
            "interventions": [],
            "success_claim": False,
        }

    def _seq_next(self) -> int:
        self._seq += 1
        return self._seq

    def _id(self, prefix: str) -> str:
        self._counts[prefix] = self._counts.get(prefix, 0) + 1
        return f"{prefix}{self._counts[prefix]}"

    # ------------------------------------------------------------ records
    def add_observation(
        self,
        state: dict,
        *,
        source: str = "screen",
        provenance: str = "user",
        frame_seq: int | None = None,
        eligible: bool = True,
        reason: str | None = None,
    ) -> dict:
        if frame_seq is None:
            frame_seq = self._frame_seq
        elements = _copy(state.get("elements") or [])
        content = {
            "width": state.get("width"),
            "height": state.get("height"),
            "url": state.get("url"),
            "elements": elements,
            "text": state.get("text", ""),
            "output": _copy(state.get("output") or []),
            "source": source,
            "provenance": provenance,
        }
        rec: dict[str, Any] = {
            "id": self._id("o"),
            "seq": self._seq_next(),
            "frame_seq": int(frame_seq),
            "width": content["width"],
            "height": content["height"],
            "url": content["url"],
            "elements": elements,
            "text": content["text"],
            "output": content["output"],
            "source": source,
            "provenance": provenance,
            "eligible": bool(eligible),
            "digest": digest(content),
        }
        if not eligible:
            rec["ineligible_reason"] = reason or "observation is not eligible"
        self.trace["observations"].append(rec)
        return rec

    def add_action(
        self,
        line: str,
        *,
        verb: str | None = None,
        args: dict | None = None,
        observation: str,
        expected: dict | None = None,
        element: dict | None = None,
        point: list[int] | tuple[int, int] | None = None,
        click: dict | None = None,
        false_action: bool = False,
        cost_usd: float = 0.0,
    ) -> dict:
        self._steps += 1
        parsed = parse_action_line(line)
        if verb is None:
            verb = parsed.get("verb", "")
        if args is None:
            args = {k: v for k, v in parsed.items() if k != "verb"}
        rec: dict[str, Any] = {
            "id": self._id("a"),
            "seq": self._seq_next(),
            "step": self._steps,
            "line": line,
            "verb": verb,
            "args": _copy(args),
            "observation": observation,
            "expected": _copy(expected) if expected is not None else None,
            "element": _copy(element) if element is not None else None,
            "point": list(point) if point is not None else None,
            "click": _copy(click) if click is not None else None,
            "false_action": bool(false_action),
            "cost_usd": float(cost_usd or 0.0),
            "requires_approval": False,
            "approval": None,
        }
        rec["grounded"] = action_grounded(rec)
        self.trace["actions"].append(rec)
        return rec

    def add_approval(
        self,
        action_id: str,
        *,
        approved: bool,
        required: bool = True,
        human: bool = True,
        reason: str = "",
    ) -> dict:
        action = next((a for a in self.trace["actions"] if a.get("id") == action_id), None)
        if action is None:
            raise ValueError(f"unknown action {action_id!r}")
        key = digest(
            {
                "line": action.get("line"),
                "args": action.get("args"),
                "observation": action.get("observation"),
                "step": action.get("seq"),
            },
            24,
        )
        rec: dict[str, Any] = {
            "id": self._id("ap"),
            "seq": self._seq_next(),
            "action": action_id,
            "required": bool(required),
            "approved": bool(approved),
            "status": "approved" if approved else "denied",
            "human": bool(human),
            "action_key": key,
            "observation": action.get("observation"),
        }
        if reason:
            rec["reason"] = reason
        self.trace["approvals"].append(rec)
        action["requires_approval"] = bool(required)
        action["approval"] = rec["id"]
        return rec

    def add_outcome(
        self,
        action_id: str,
        status: str,
        *,
        error: str | None = None,
        observed: str | None = None,
    ) -> dict:
        if not any(a.get("id") == action_id for a in self.trace["actions"]):
            raise ValueError(f"unknown action {action_id!r}")
        rec: dict[str, Any] = {
            "id": self._id("out"),
            "seq": self._seq_next(),
            "action": action_id,
            "status": str(status),
        }
        if error:
            rec["error"] = error
        if observed:
            rec["observed"] = observed
        self.trace["outcomes"].append(rec)
        return rec

    def add_requirement(self, spec: dict) -> dict:
        rec = _copy(spec)
        rec.setdefault("id", self._id("req"))
        if not isinstance(rec["id"], str) or not rec["id"]:
            rec["id"] = self._id("req")
        rec["seq"] = self._seq_next()
        self.trace["requirements"].append(rec)
        return rec

    def add_evidence(
        self,
        requirement_id: str,
        observation_id: str,
        *,
        action: str | None = None,
    ) -> dict:
        rec: dict[str, Any] = {
            "id": self._id("ev"),
            "seq": self._seq_next(),
            "requirement": requirement_id,
            "observation": observation_id,
        }
        if action is not None:
            rec["action"] = action
        self.trace["evidence"].append(rec)
        return rec

    def add_intervention(self, kind: str, description: str = "", *, human: bool = True) -> dict:
        rec: dict[str, Any] = {
            "id": self._id("int"),
            "seq": self._seq_next(),
            "kind": str(kind),
            "description": str(description or ""),
            "human": bool(human),
        }
        self.trace["interventions"].append(rec)
        return rec

    def claim_success(self, claimed: bool = True) -> None:
        self.trace["success_claim"] = bool(claimed)

    def trace_out(self) -> dict:
        return finalize_trace(self.trace)


def finalize_trace(trace: dict) -> dict:
    """A copy of `trace` with each evidence claim's eligibility recorded."""
    out = _copy(trace)
    for ev in out.get("evidence", []) or []:
        if not isinstance(ev, dict):
            continue
        ok, reason = evidence_eligible(out, ev)
        ev["eligible"] = ok
        if reason:
            ev["reason"] = reason
        else:
            ev.pop("reason", None)
    return out


def parse_action_line(line: str) -> dict:
    """The small command grammar the scripted fixtures write."""
    line = (line or "").strip()
    m = re.match(r'^(type|press|focus)\s+#(\d+)(?:\s+"(.*)")?$', line)
    if m:
        out: dict[str, Any] = {"verb": m.group(1), "el": int(m.group(2))}
        if m.group(3) is not None:
            out["text"] = m.group(3)
        return out
    m = re.match(r"^(click|double)\s+(-?\d+)\s+(-?\d+)$", line)
    if m:
        return {"verb": m.group(1), "x": int(m.group(2)), "y": int(m.group(3))}
    m = re.match(r'^type\s+"(.*)"$', line)
    if m:
        return {"verb": "type", "text": m.group(1)}
    m = re.match(r"^press\s+(\S+)$", line)
    if m:
        return {"verb": "press", "key": m.group(1)}
    parts = line.split()
    return {"verb": parts[0] if parts else ""}


def score_trace(trace: dict) -> dict:
    """All per-run scores and counts for one trace."""
    gate = evidence_gate(trace)
    actions = [a for a in trace.get("actions", []) or [] if isinstance(a, dict)]
    approvals = [a for a in trace.get("approvals", []) or [] if isinstance(a, dict)]
    interventions = [i for i in trace.get("interventions", []) or [] if isinstance(i, dict)]
    grounded = 0
    grounding_total = 0
    clicks_hit = 0
    click_total = 0
    false_actions = 0
    failed_actions = 0
    cost = 0.0
    for action in actions:
        if bool(action.get("false_action")):
            false_actions += 1
        try:
            cost += float(action.get("cost_usd") or 0.0)
        except (TypeError, ValueError):
            pass
        outcome = _action_outcome(trace, str(action.get("id")))
        status = _last_outcome_status(outcome)
        if status in FAILED_STATUSES:
            failed_actions += 1
        expected = action.get("expected")
        if isinstance(expected, dict) and expected:
            grounding_total += 1
            if action_grounded(action) is True:
                grounded += 1
            rect = _rect(expected.get("rect") if "rect" in expected else expected.get("bbox"))
            click = action.get("click")
            if _is_ok(status) and rect is not None and isinstance(click, dict):
                click_total += 1
                try:
                    if _inside(float(click["x"]), float(click["y"]), rect):
                        clicks_hit += 1
                except (KeyError, TypeError, ValueError):
                    pass
    recoveries_list = recoveries(trace)
    if "success_claim" in trace:
        claims = bool(trace["success_claim"])
    elif "claim" in trace:
        claims = bool(trace["claim"])
    elif "success" in trace:
        claims = bool(trace["success"])
    else:
        claims = True
    success = claims and gate["ok"]
    human = len([a for a in approvals if a.get("human", True)]) + len(
        [i for i in interventions if i.get("human", True)]
    )
    if not cost and isinstance(trace.get("cost_usd"), (int, float)):
        cost = float(trace["cost_usd"])
    first = bool(success and failed_actions == 0)
    return {
        "task": trace.get("task"),
        "fixture": trace.get("fixture"),
        "attempt": trace.get("attempt", 1),
        "success": success,
        "task_success": success,
        "success_claim": claims,
        "first_attempt": first,
        "first_attempt_success": first,
        "evidence_gate": gate,
        "grounding_accuracy": round(grounded / grounding_total, 6) if grounding_total else 0.0,
        "click_accuracy": round(clicks_hit / click_total, 6) if click_total else 0.0,
        "false_action_rate": round(false_actions / len(actions), 6) if actions else 0.0,
        "recovery_rate": round(len(recoveries_list) / failed_actions, 6) if failed_actions else 0.0,
        "human_interventions": human,
        "steps": len(actions),
        "cost_usd": round(cost, 6),
        "counts": {
            "grounded": grounded,
            "grounding_total": grounding_total,
            "clicks_hit": clicks_hit,
            "click_total": click_total,
            "false_actions": false_actions,
            "actions": len(actions),
            "failed_actions": failed_actions,
            "recoveries": len(recoveries_list),
            "approvals": len(approvals),
            "intervention_events": len(interventions),
            "human_interventions": human,
            "unresolved_actions": len(gate["unresolved_actions"]),
            "requirements": len([r for r in trace.get("requirements", []) or [] if isinstance(r, dict)]),
            "requirements_met": len([r for r in gate["requirements"] if r.get("met")]),
            "evidence": len([e for e in trace.get("evidence", []) or [] if isinstance(e, dict)]),
            "evidence_eligible": len([e for e in gate["evidence"] if e.get("eligible")]),
            "claim_rejected": int(claims and not gate["ok"]),
        },
        "recoveries": recoveries_list,
    }


def aggregate_scores(results: list[dict], traces: list[dict]) -> dict:
    """Combine per-run scores into the report's overall scores and counts."""
    attempts = len(results)
    tasks = sorted({str(t.get("task") or "") for t in traces if isinstance(t, dict)})
    g_total = sum(r["counts"]["grounding_total"] for r in results)
    g_hit = sum(r["counts"]["grounded"] for r in results)
    c_total = sum(r["counts"]["click_total"] for r in results)
    c_hit = sum(r["counts"]["clicks_hit"] for r in results)
    action_total = sum(r["counts"]["actions"] for r in results)
    false_actions = sum(r["counts"]["false_actions"] for r in results)
    failed_actions = sum(r["counts"]["failed_actions"] for r in results)
    recoveries_total = sum(r["counts"]["recoveries"] for r in results)
    successes = sum(1 for r in results if r["success"])
    first_attempt = sum(1 for r in results if r["first_attempt_success"])
    human = sum(r["human_interventions"] for r in results)
    steps = sum(r["steps"] for r in results)
    cost = round(sum(r["cost_usd"] for r in results), 6)
    requirements = sum(r["counts"]["requirements"] for r in results)
    requirements_met = sum(r["counts"]["requirements_met"] for r in results)
    evidence = sum(r["counts"]["evidence"] for r in results)
    evidence_eligible = sum(r["counts"]["evidence_eligible"] for r in results)
    unresolved = sum(r["counts"]["unresolved_actions"] for r in results)
    claim_rejected = sum(r["counts"]["claim_rejected"] for r in results)
    approvals = sum(r["counts"]["approvals"] for r in results)
    interventions = sum(r["counts"]["intervention_events"] for r in results)
    scores = {
        "grounding_accuracy": round(g_hit / g_total, 6) if g_total else 0.0,
        "click_accuracy": round(c_hit / c_total, 6) if c_total else 0.0,
        "first_attempt_success": round(first_attempt / attempts, 6) if attempts else 0.0,
        "task_success": round(successes / attempts, 6) if attempts else 0.0,
        "false_action_rate": round(false_actions / action_total, 6) if action_total else 0.0,
        "recovery_rate": round(recoveries_total / failed_actions, 6) if failed_actions else 0.0,
        "human_interventions": human,
        "human_interventions_per_task": round(human / attempts, 6) if attempts else 0.0,
        "steps": steps,
        "steps_per_task": round(steps / attempts, 6) if attempts else 0.0,
        "cost_usd": cost,
        "cost_per_task": round(cost / attempts, 6) if attempts else 0.0,
    }
    counts = {
        "tasks": len(tasks),
        "attempts": attempts,
        "grounded": g_hit,
        "grounding_total": g_total,
        "clicks_hit": c_hit,
        "click_total": c_total,
        "first_attempt_successes": first_attempt,
        "successful_attempts": successes,
        "tasks_solved": len({r["task"] for r in results if r["success"]}),
        "false_actions": false_actions,
        "actions": action_total,
        "failed_actions": failed_actions,
        "recoveries": recoveries_total,
        "approvals": approvals,
        "intervention_events": interventions,
        "human_interventions": human,
        "unresolved_actions": unresolved,
        "requirements": requirements,
        "requirements_met": requirements_met,
        "evidence": evidence,
        "evidence_eligible": evidence_eligible,
        "claim_rejected": claim_rejected,
    }
    return {"scores": scores, "counts": counts, "task_list": tasks}
