"""Model-free deterministic replay of recorded evaluation traces.

A saved trace already carries every exact observation and action. Replay
scores it again from those records, and for the built-in scripted fixtures it
also re-runs the fixture state machine with the recorded actions and requires
every observation digest to match. No model, no network and no live screen are
used. A trace recorded against a real fixture (`replayable: false`) is only
re-scored from its recorded observations and actions, never replayed against
the desktop.
"""

from __future__ import annotations

from typing import Any

from .fixtures import FIXTURES, find_task
from .model import canonical, digest, evidence_gate, finalize_trace, score_trace
from .report import build_report


class ReplayError(ValueError):
    """The trace does not match what the deterministic fixture replays."""


def load_traces(data: Any) -> list[dict]:
    """Traces from a saved trace file, a report, one trace, or a list."""
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        if isinstance(data.get("trace"), dict) and isinstance(data["trace"].get("runs"), list):
            items = data["trace"]["runs"]
        elif isinstance(data.get("runs"), list) and data.get("version") == 1 and "observations" not in data:
            items = data["runs"]
        else:
            items = [data]
    else:
        raise ReplayError("trace must be a JSON object or list")
    out: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            raise ReplayError("each run in a trace must be a JSON object")
        if isinstance(item.get("trace"), dict) and "observations" not in item:
            item = item["trace"]
        out.append(finalize_trace(item))
    return out


def _observation_digest(observation: dict) -> str:
    content = {
        "width": observation.get("width"),
        "height": observation.get("height"),
        "url": observation.get("url"),
        "elements": observation.get("elements") or [],
        "text": observation.get("text", ""),
        "output": observation.get("output") or [],
        "source": observation.get("source"),
        "provenance": observation.get("provenance"),
    }
    return digest(content)


def _check_observation(recorded: dict, fresh: dict, source: str, provenance: str) -> None:
    content = {
        "width": fresh.get("width"),
        "height": fresh.get("height"),
        "url": fresh.get("url"),
        "elements": fresh.get("elements") or [],
        "text": fresh.get("text", ""),
        "output": fresh.get("output") or [],
        "source": source,
        "provenance": provenance,
    }
    want = _observation_digest(recorded)
    got = digest(content)
    recorded_digest = recorded.get("digest")
    if isinstance(recorded_digest, str) and recorded_digest and recorded_digest != want:
        raise ReplayError(
            f"observation {recorded.get('id')!r} does not match its recorded content "
            f"(recorded digest {recorded_digest}, content {want})"
        )
    if want != got or canonical(recorded.get("elements")) != canonical(content["elements"]):
        raise ReplayError(
            f"observation {recorded.get('id')!r} does not match the replayed fixture "
            f"(trace digest {want}, replay digest {got})"
        )


def verify_scripted_trace(trace: dict) -> dict:
    """Re-run the deterministic fixture for a scripted trace and check every
    recorded observation. Returns replay counts. Raises ReplayError on drift."""
    fixture_name = trace.get("fixture")
    fixture = FIXTURES.get(fixture_name) if isinstance(fixture_name, str) else None
    if fixture is None or trace.get("replayable") is False:
        return {"exact": False, "observations_replayed": 0, "actions_replayed": 0}
    task = find_task(str(trace.get("task") or ""))
    state = fixture.initial(task) if task is not None else fixture.initial(None)  # type: ignore[arg-type]
    observations = sorted(
        (o for o in trace.get("observations", []) or [] if isinstance(o, dict)),
        key=lambda o: int(o.get("seq") or 0),
    )
    actions = sorted(
        (a for a in trace.get("actions", []) or [] if isinstance(a, dict)),
        key=lambda a: int(a.get("seq") or 0),
    )
    outcomes = [o for o in trace.get("outcomes", []) or [] if isinstance(o, dict)]
    if not observations:
        raise ReplayError("trace has no observations to replay")
    obs_by_id = {o.get("id"): o for o in observations}
    frame_seq = int(observations[0].get("frame_seq") or 1)
    wanted = fixture.observe(state)
    _check_observation(observations[0], wanted, fixture.observation_source, fixture.observation_provenance)
    replayed_obs = 1
    replayed_actions = 0
    for action in actions:
        action_id = action.get("id")
        line = str(action.get("line") or "")
        proposed_from = obs_by_id.get(action.get("observation"))
        if proposed_from is None:
            raise ReplayError(f"action {action_id!r} refers to a missing observation")
        parsed, element, _point, _click = fixture.resolve(proposed_from, line)
        outcome = None
        for out in outcomes:
            if isinstance(out, dict) and out.get("action") == action_id:
                outcome = out
        status = outcome.get("status") if isinstance(outcome, dict) else None
        if status == "ok":
            changed, output = fixture.apply(state, parsed, element)
            if output:
                state.setdefault("output", []).append(output)
            if changed:
                frame_seq += 1
            replayed_actions += 1
        following = next(
            (o for o in observations if int(o.get("seq") or 0) > int(action.get("seq") or 0)),
            None,
        )
        after = fixture.observe(state)
        if following is not None:
            _check_observation(following, after, fixture.observation_source, fixture.observation_provenance)
            replayed_obs += 1
    return {"exact": True, "observations_replayed": replayed_obs, "actions_replayed": replayed_actions}


def replay_traces(traces: list[dict], *, seed: int | None = None) -> dict:
    """Verify (where replayable) and re-score saved traces into a report."""
    exact = 0
    obs_total = 0
    act_total = 0
    for trace in traces:
        info = verify_scripted_trace(trace)
        if info["exact"]:
            exact += 1
        obs_total += info["observations_replayed"]
        act_total += info["actions_replayed"]
    used_seed = seed if seed is not None else (traces[0].get("seed", 1) if traces else 1)
    fixtures = list(dict.fromkeys(str(t.get("fixture")) for t in traces if t.get("fixture")))
    replay_info = {
        "verified": True,
        "exact_replays": exact,
        "replayed_runs": len(traces),
        "observations_replayed": obs_total,
        "actions_replayed": act_total,
        "model_free": True,
    }
    return build_report(traces, mode="replay", seed=int(used_seed or 1), fixtures=fixtures, replay_info=replay_info)


def replay_json(data: Any, *, seed: int | None = None) -> dict:
    """Load any saved trace shape and replay it deterministically."""
    traces = load_traces(data)
    if not traces:
        raise ReplayError("trace contains no runs")
    report = replay_traces(traces, seed=seed)
    # Re-scores must agree with a fresh scoring of the same records.
    for trace in traces:
        gate = evidence_gate(trace)
        if gate["ok"] != score_trace(trace)["evidence_gate"]["ok"]:
            raise ReplayError("replay score is not deterministic")
    return report
