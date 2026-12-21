"""Compare two recorded runs without printing the actions or planner output."""

from __future__ import annotations

import math
from pathlib import Path
from statistics import median

from .clock import CLOCKS, ActionTiming
from .telemetry import RunRecordError, iter_run

_METRICS = (*CLOCKS, "line", "total")


def _samples(path: Path) -> dict[str, list[float]]:
    if path.is_dir():
        files = (p for p in path.glob("*.jsonl") if p.is_file())
        latest = max(files, key=lambda p: (p.stat().st_mtime_ns, p.name), default=None)
        if latest is None:
            raise ValueError("no run logs")
        path = latest

    samples: dict[str, list[float]] = {name: [] for name in _METRICS}
    for event in iter_run(path):
        if event["type"] != "timing":
            continue
        marks: dict = {k: event.get(k) for k in ActionTiming.__dataclass_fields__ if k.endswith("_t")}
        try:
            if any(type(v) not in (int, float) or not math.isfinite(v) for v in marks.values() if v is not None):
                raise ValueError
            for name, value in ActionTiming(0, 0, "", **marks).clocks().items():
                if value is not None:
                    if not math.isfinite(value):
                        raise ValueError
                    samples[name].append(value)
        except (ValueError, OverflowError):
            raise ValueError("invalid action timestamp") from None
    if not any(samples.values()):
        raise ValueError("no action timing samples")
    return samples


def _stats(values: list[float]) -> tuple[float, float] | None:
    if not values:
        return None
    values.sort()
    return median(values), values[math.ceil(0.95 * len(values)) - 1]


def compare(baseline: Path, current: Path) -> str:
    runs = []
    for label, path in (("baseline", baseline), ("current", current)):
        try:
            runs.append(_samples(path))
        except OSError as exc:
            raise ValueError(f"{label}: {exc.strerror}") from None
        except (RunRecordError, ValueError) as exc:
            raise ValueError(f"{label}: {exc}") from None

    rows = ["clock (ms)     base_n    median       p95    now_n    median       p95    Δmedian      Δp95"]
    for name in _METRICS:
        line = f"{name:<14}"
        before, after = (_stats(run[name]) for run in runs)
        for run, stats in zip(runs, (before, after)):
            line += f"{len(run[name]):7d}"
            line += f" {stats[0]:9.1f} {stats[1]:9.1f}" if stats else f" {'-':>9} {'-':>9}"
        if before and after:
            line += f" {after[0] - before[0]:+9.1f} {after[1] - before[1]:+9.1f}"
        else:
            line += f" {'-':>9} {'-':>9}"
        rows.append(line)
    return "\n".join(rows)
