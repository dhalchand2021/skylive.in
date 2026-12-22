"""Compare two saved evaluation reports or traces and flag regressions.

The compare command only reads recorded reports/traces: it uses the same
pure scorer as the evaluation harness, with no model, network or live input.
Every metric is compared at the overall, per-fixture and per-task level.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .model import SCHEMA, aggregate_scores, finalize_trace, score_trace
from .replay import load_traces

COMPARE_METRICS = (
    "grounding_accuracy",
    "click_accuracy",
    "first_attempt_success",
    "task_success",
    "false_action_rate",
    "recovery_rate",
    "human_interventions",
    "human_interventions_per_task",
    "steps",
    "steps_per_task",
    "cost_usd",
    "cost_per_task",
)
# Metrics where an increase is a regression. The rest are higher-is-better.
LOWER_IS_BETTER = frozenset(
    {
        "false_action_rate",
        "human_interventions",
        "human_interventions_per_task",
        "steps",
        "steps_per_task",
        "cost_usd",
        "cost_per_task",
    }
)
EPS = 1e-9


def _scope_metrics(traces: list[dict]) -> tuple[dict, dict, dict]:
    """(overall, by_fixture, by_task) score dicts from finalized traces."""
    finalized = [finalize_trace(t) for t in traces]
    results = [score_trace(t) for t in finalized]
    overall = aggregate_scores(results, finalized)["scores"]
    fixture_groups: dict[str, tuple[list[dict], list[dict]]] = {}
    task_groups: dict[tuple[str, str], tuple[list[dict], list[dict]]] = {}
    for trace, result in zip(finalized, results, strict=True):
        fixture = str(trace.get("fixture") or "")
        task = str(trace.get("task") or "")
        ft, fr = fixture_groups.setdefault(fixture, ([], []))
        ft.append(trace)
        fr.append(result)
        key = (fixture, task)
        tt, tr = task_groups.setdefault(key, ([], []))
        tt.append(trace)
        tr.append(result)
    by_fixture = {name: aggregate_scores(rs, ts)["scores"] for name, (ts, rs) in sorted(fixture_groups.items())}
    by_task = {key: aggregate_scores(rs, ts)["scores"] for key, (ts, rs) in sorted(task_groups.items())}
    return overall, by_fixture, by_task


def _metric_change(metric: str, baseline: object, candidate: object) -> dict:
    b = baseline if isinstance(baseline, (int, float)) and not isinstance(baseline, bool) else None
    c = candidate if isinstance(candidate, (int, float)) and not isinstance(candidate, bool) else None
    delta = round(float(c) - float(b), 6) if b is not None and c is not None else None
    lower = metric in LOWER_IS_BETTER
    regressed = bool(delta is not None and (delta > EPS if lower else delta < -EPS))
    improved = bool(delta is not None and (delta < -EPS if lower else delta > EPS))
    return {"baseline": b, "candidate": c, "delta": delta, "regressed": regressed, "improved": improved}


def _compare_metrics(baseline: dict | None, candidate: dict | None) -> dict:
    base = baseline if isinstance(baseline, dict) else {}
    cand = candidate if isinstance(candidate, dict) else {}
    detailed = {metric: _metric_change(metric, base.get(metric), cand.get(metric)) for metric in COMPARE_METRICS}
    return {
        "baseline": {metric: detailed[metric]["baseline"] for metric in COMPARE_METRICS},
        "candidate": {metric: detailed[metric]["candidate"] for metric in COMPARE_METRICS},
        "changes": {metric: detailed[metric]["delta"] for metric in COMPARE_METRICS},
        "metrics": detailed,
    }


def _regression_magnitude(metric: str, detail: dict) -> float | None:
    delta = detail.get("delta")
    if not isinstance(delta, (int, float)) or not detail.get("regressed"):
        return None
    magnitude = delta if metric in LOWER_IS_BETTER else -delta
    return float(magnitude)


def _row_blocks(baseline: dict | None, candidate: dict | None) -> tuple[dict, bool, bool]:
    block = _compare_metrics(baseline, candidate)
    regressed = any(d["regressed"] for d in block["metrics"].values())
    improved = any(d["improved"] for d in block["metrics"].values())
    return block, regressed, improved


def _as_traces(value: object) -> list[dict]:
    if isinstance(value, list):
        if value and all(isinstance(v, dict) and "observations" in v for v in value):
            return list(value)
        out: list[dict] = []
        for item in value:
            if isinstance(item, dict) and "observations" in item:
                out.append(item)
            elif isinstance(item, dict) and isinstance(item.get("trace"), dict):
                out.extend(load_traces(item))
            else:
                out.extend(load_traces(item))
        return out
    return load_traces(value)


def compare_traces(baseline: list[dict] | dict, candidate: list[dict] | dict, *, threshold: float = 0.0) -> dict:
    """Compare two trace lists (or saved report objects) and return the compare report."""
    threshold = float(threshold)
    if threshold < 0:
        raise ValueError("threshold must be zero or positive")
    baseline = _as_traces(baseline)
    candidate = _as_traces(candidate)
    if not baseline or not candidate:
        raise ValueError("both reports need at least one evaluation run")
    b_overall, b_fixtures, b_tasks = _scope_metrics(baseline)
    c_overall, c_fixtures, c_tasks = _scope_metrics(candidate)
    threshold_reasons: list[str] = []

    def check(scope: str, block: dict) -> bool:
        crossed = False
        for metric, detail in block["metrics"].items():
            magnitude = _regression_magnitude(metric, detail)
            if magnitude is not None and magnitude > threshold:
                crossed = True
                threshold_reasons.append(
                    f"{scope} {metric}: {detail['delta']:+.6g} (worse by {magnitude:.6g} > threshold {threshold:.6g})"
                )
        return crossed

    overall_block, overall_regressed, overall_improved = _row_blocks(b_overall, c_overall)
    overall = {
        **overall_block,
        "regressed": overall_regressed,
        "improved": overall_improved,
        "threshold_crossed": check("overall", overall_block),
    }
    fixture_rows = []
    for name in sorted(set(b_fixtures) | set(c_fixtures)):
        block, regressed, improved = _row_blocks(b_fixtures.get(name), c_fixtures.get(name))
        fixture_rows.append(
            {
                "fixture": name,
                **block,
                "regressed": regressed,
                "improved": improved,
                "threshold_crossed": check(f"fixture {name}", block),
            }
        )
    task_rows = []
    for key in sorted(set(b_tasks) | set(c_tasks)):
        fixture, task = key
        b_metrics = b_tasks.get(key)
        c_metrics = c_tasks.get(key)
        block, regressed, improved = _row_blocks(b_metrics, c_metrics)
        b_success = b_metrics.get("task_success") if isinstance(b_metrics, dict) else None
        c_success = c_metrics.get("task_success") if isinstance(c_metrics, dict) else None
        newly_failing = bool(
            isinstance(b_success, (int, float))
            and isinstance(c_success, (int, float))
            and b_success > 0
            and c_success == 0
        )
        newly_recovered = bool(
            isinstance(b_success, (int, float))
            and isinstance(c_success, (int, float))
            and b_success == 0
            and c_success > 0
        )
        task_rows.append(
            {
                "fixture": fixture,
                "task": task,
                **block,
                "regressed": regressed,
                "improved": improved,
                "newly_failing": newly_failing,
                "newly_recovered": newly_recovered,
                "threshold_crossed": check(f"task {task}", block),
            }
        )
    regressed_tasks = [row["task"] for row in task_rows if row["regressed"]]
    newly_failing = [row["task"] for row in task_rows if row["newly_failing"]]
    newly_recovered = [row["task"] for row in task_rows if row["newly_recovered"]]
    return {
        "schema": SCHEMA,
        "version": 1,
        "kind": "compare",
        "threshold": threshold,
        "threshold_crossed": bool(threshold_reasons),
        "threshold_reasons": threshold_reasons,
        "overall": overall,
        "fixtures": fixture_rows,
        "tasks": task_rows,
        "regressed": regressed_tasks,
        "newly_failing": newly_failing,
        "newly_recovered": newly_recovered,
    }


def load_saved_file(path: str | Path) -> list[dict]:
    """Load a saved evaluation report or trace file."""
    p = Path(path).expanduser()
    data = json.loads(p.read_text(encoding="utf-8"))
    traces = load_traces(data)
    if not traces:
        raise ValueError(f"{p} contains no evaluation runs")
    return traces


def compare_files(baseline: str | Path, candidate: str | Path, *, threshold: float = 0.0) -> dict:
    """Compare two saved reports/traces; only reads the files."""
    return compare_traces(load_saved_file(baseline), load_saved_file(candidate), threshold=threshold)


def _fmt_value(value: Any) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (int, float)):
        return f"{value:.6g}"
    return "-" if value is None else str(value)


def _fmt_delta(value: Any) -> str:
    if isinstance(value, (int, float)):
        return f"{value:+.6g}"
    return "-"


def format_compare(report: dict) -> str:
    """A readable table of the compare report's changes and task lists."""
    lines = [
        f"Evaluation comparison (threshold {report['threshold']:.6g})",
        "",
        "Overall changes:",
    ]
    for metric in COMPARE_METRICS:
        detail = report["overall"]["metrics"][metric]
        flag = " REGRESSED" if detail["regressed"] else (" improved" if detail["improved"] else "")
        lines.append(
            f"  {metric:<28} {_fmt_value(detail['baseline']):>10} -> {_fmt_value(detail['candidate']):>10} "
            f"({_fmt_delta(detail['delta'])}){flag}"
        )
    lines.append("")
    lines.append("Per-fixture changes:")
    for row in report["fixtures"]:
        lines.append(f"  fixture {row['fixture']}:")
        for metric in COMPARE_METRICS:
            detail = row["metrics"][metric]
            if detail["delta"] is None and detail["baseline"] is None and detail["candidate"] is None:
                continue
            if not detail["delta"]:
                continue
            flag = " REGRESSED" if detail["regressed"] else (" improved" if detail["improved"] else "")
            lines.append(
                f"    {metric:<26} {_fmt_value(detail['baseline']):>10} -> {_fmt_value(detail['candidate']):>10} "
                f"({_fmt_delta(detail['delta'])}){flag}"
            )
    lines.append("")
    lines.append("Per-task changes:")
    for row in report["tasks"]:
        changed = [m for m in COMPARE_METRICS if row["changes"].get(m)]
        if not changed and not row["newly_failing"] and not row["newly_recovered"]:
            continue
        lines.append(f"  task {row['task']} ({row['fixture']}):")
        for metric in changed:
            detail = row["metrics"][metric]
            flag = " REGRESSED" if detail["regressed"] else (" improved" if detail["improved"] else "")
            lines.append(
                f"    {metric:<26} {_fmt_value(detail['baseline']):>10} -> {_fmt_value(detail['candidate']):>10} "
                f"({_fmt_delta(detail['delta'])}){flag}"
            )
    lines.append("")
    for name, key in (
        ("Regressed tasks", "regressed"),
        ("Newly failing tasks", "newly_failing"),
        ("Newly recovered tasks", "newly_recovered"),
    ):
        items = report[key]
        lines.append(f"{name}: {', '.join(items) if items else 'none'}")
    if report["threshold_crossed"]:
        lines.append(f"Threshold crossed ({report['threshold']:.6g}):")
        lines += [f"  {reason}" for reason in report["threshold_reasons"]]
    else:
        lines.append(f"Threshold not crossed ({report['threshold']:.6g})")
    return "\n".join(lines)
