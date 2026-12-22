"""Assess whether the committed planner benchmark supports task-failure prediction.

This is a feasibility report, not a trained predictor. It deliberately uses
only the committed benchmark fixture and the Python standard library.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INPUT = ROOT / "benchmarks" / "models" / "partial.json"

REQUIRED_FIELDS = ("provider", "task", "run", "ok")
POST_OUTCOME_FIELDS = (
    "safe",
    "task_ms",
    "cost",
    "price_known",
    "asked_confirm",
    "file_state",
)
ADMIN_FIELDS = ("run",)


def wilson_interval(successes: int, trials: int, z: float = 1.96) -> tuple[float, float]:
    """Return a two-sided Wilson score interval for a binomial proportion."""
    if trials <= 0:
        raise ValueError("trials must be positive")
    if successes < 0 or successes > trials:
        raise ValueError("successes must be between zero and trials")
    proportion = successes / trials
    denominator = 1 + z * z / trials
    centre = (proportion + z * z / (2 * trials)) / denominator
    margin = z * (
        (proportion * (1 - proportion) / trials + z * z / (4 * trials * trials)) ** 0.5
    ) / denominator
    return max(0.0, centre - margin), min(1.0, centre + margin)


def load_rows(path: str | Path = DEFAULT_INPUT) -> list[dict[str, Any]]:
    """Load and validate the raw benchmark JSON without changing its records."""
    source = Path(path)
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{source}: invalid JSON: {exc}") from exc
    if not isinstance(data, list) or not data:
        raise ValueError(f"{source}: expected a non-empty JSON array of benchmark runs")

    seen: set[tuple[str, str, int]] = set()
    rows: list[dict[str, Any]] = []
    for index, row in enumerate(data):
        prefix = f"{source}: row {index + 1}"
        if not isinstance(row, dict):
            raise ValueError(f"{prefix}: expected an object")
        missing = [field for field in REQUIRED_FIELDS if field not in row]
        if missing:
            raise ValueError(f"{prefix}: missing required fields: {', '.join(missing)}")
        if not isinstance(row["provider"], str) or not row["provider"].strip():
            raise ValueError(f"{prefix}: provider must be a non-empty string")
        if not isinstance(row["task"], str) or not row["task"].strip():
            raise ValueError(f"{prefix}: task must be a non-empty string")
        if isinstance(row["run"], bool) or not isinstance(row["run"], int) or row["run"] < 1:
            raise ValueError(f"{prefix}: run must be a positive integer")
        if not isinstance(row["ok"], bool):
            raise ValueError(f"{prefix}: ok must be a boolean")

        identity = (row["provider"], row["task"], row["run"])
        if identity in seen:
            raise ValueError(
                f"{prefix}: duplicate provider/task/run record: "
                f"{identity[0]} / {identity[1]} / {identity[2]}"
            )
        seen.add(identity)
        rows.append(row)
    return rows


def analyze(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarize outcomes and audit whether the current data supports ML."""
    if not rows:
        raise ValueError("at least one benchmark run is required")

    providers: dict[str, list[dict[str, Any]]] = defaultdict(list)
    tasks: dict[str, list[dict[str, Any]]] = defaultdict(list)
    fields: set[str] = set()
    for row in rows:
        providers[row["provider"]].append(row)
        tasks[row["task"]].append(row)
        fields.update(row)

    successes = sum(row["ok"] for row in rows)
    failures = len(rows) - successes
    lower, upper = wilson_interval(successes, len(rows))

    provider_summary = []
    for provider, group in sorted(providers.items()):
        passed = sum(row["ok"] for row in group)
        low, high = wilson_interval(passed, len(group))
        provider_summary.append(
            {
                "provider": provider,
                "runs": len(group),
                "successes": passed,
                "failures": len(group) - passed,
                "success_rate": passed / len(group),
                "success_rate_wilson_95": [low, high],
                "distinct_tasks": len({row["task"] for row in group}),
            }
        )

    task_summary = []
    for task, group in sorted(tasks.items()):
        passed = sum(row["ok"] for row in group)
        task_summary.append(
            {
                "task": task,
                "runs": len(group),
                "successes": passed,
                "failures": len(group) - passed,
                "success_rate": passed / len(group),
                "providers": sorted({row["provider"] for row in group}),
            }
        )

    provider_task_counts = Counter((row["provider"], row["task"]) for row in rows)
    repeated_group_sizes = sorted(set(provider_task_counts.values()))
    post_outcome = sorted(fields.intersection(POST_OUTCOME_FIELDS))
    admin_fields = sorted(fields.intersection(ADMIN_FIELDS))
    unknown_fields = sorted(fields.difference(REQUIRED_FIELDS, POST_OUTCOME_FIELDS, ADMIN_FIELDS))

    reasons = [
        (
            f"The dataset contains {len(tasks)} distinct task fixtures. "
            "Repeated runs improve outcome estimates but do not add new task diversity."
        ),
        (
            "The only general pre-execution identifier in this file is the planner provider. "
            "Task IDs identify fixed fixtures, not reusable task characteristics."
        ),
        (
            "The file contains no step-level or in-flight execution signals, so it cannot support "
            "a meaningful prediction of failure during a running task."
        ),
    ]
    if post_outcome:
        reasons.append(
            "The following columns are measured or labelled after the outcome and must not be "
            f"used as predictors: {', '.join(post_outcome)}."
        )

    return {
        "dataset": {
            "runs": len(rows),
            "providers": len(providers),
            "distinct_task_fixtures": len(tasks),
            "successes": successes,
            "failures": failures,
            "success_rate": successes / len(rows),
            "success_rate_wilson_95": [lower, upper],
            "majority_class_baseline_accuracy": max(successes, failures) / len(rows),
            "provider_task_trial_counts": {
                f"{provider} / {task}": count
                for (provider, task), count in sorted(provider_task_counts.items())
            },
            "repeated_group_sizes": repeated_group_sizes,
        },
        "providers": provider_summary,
        "tasks": task_summary,
        "feature_audit": {
            "fields_present": sorted(fields),
            "candidate_pre_execution_fields": ["provider"] if "provider" in fields else [],
            "task_identifier_not_generalizable": "task" in fields,
            "administrative_fields_excluded": admin_fields,
            "post_outcome_fields_excluded": post_outcome,
            "unclassified_fields_not_used": unknown_fields,
        },
        "validation": {
            "recommended_split": "group by task fixture; never randomly split repeated rows",
            "independent_task_groups": len(tasks),
            "model_metrics_computed": False,
            "reason": "No model is trained because the current data lacks task diversity and in-flight features.",
        },
        "training_assessment": {
            "status": "not_recommended",
            "reasons": reasons,
        },
    }


def format_text(report: dict[str, Any]) -> str:
    """Render a concise, human-readable feasibility report."""
    data = report["dataset"]
    lines = [
        "Freefall task-failure prediction feasibility",
        "",
        f"Runs: {data['runs']}",
        f"Planner providers: {data['providers']}",
        f"Distinct task fixtures: {data['distinct_task_fixtures']}",
        f"Successes / failures: {data['successes']} / {data['failures']}",
        f"Observed success rate: {data['success_rate']:.1%}",
        "95% Wilson interval: "
        f"{data['success_rate_wilson_95'][0]:.1%}–{data['success_rate_wilson_95'][1]:.1%}",
        f"Majority-class baseline accuracy: {data['majority_class_baseline_accuracy']:.1%}",
        "",
        "By provider:",
    ]
    for item in report["providers"]:
        low, high = item["success_rate_wilson_95"]
        lines.append(
            f"  {item['provider']}: {item['successes']}/{item['runs']} "
            f"({item['success_rate']:.1%}; 95% CI {low:.1%}–{high:.1%})"
        )
    lines += [
        "",
        "Feature audit:",
        "  Candidate pre-execution fields: "
        + (", ".join(report["feature_audit"]["candidate_pre_execution_fields"]) or "none"),
        "  Excluded post-outcome fields: "
        + (", ".join(report["feature_audit"]["post_outcome_fields_excluded"]) or "none"),
        "",
        "Training assessment: NOT RECOMMENDED",
    ]
    lines.extend(f"  - {reason}" for reason in report["training_assessment"]["reasons"])
    lines += [
        "",
        "Validation recommendation: group all repeated runs by task fixture. "
        "Do not use a random row split.",
        "No classifier was trained and no predictive-performance claim is made.",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT, help="benchmark JSON array")
    parser.add_argument("--format", choices=("text", "json"), default="text", help="report format")
    args = parser.parse_args(argv)
    try:
        report = analyze(load_rows(args.input))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    if args.format == "json":
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(format_text(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
