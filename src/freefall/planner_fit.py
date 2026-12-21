"""Filter packaged benchmark evidence without selecting or contacting a service."""

from __future__ import annotations

import json
import math
import sys

from . import first_model


def _measured(value) -> bool:
    return type(value) in (int, float) and 0 <= value < math.inf


def show(args) -> int:
    if (
        not _measured(args.max_usd)
        or not 0 <= args.min_success <= 100
        or (args.max_ms is not None and args.max_ms <= 0)
    ):
        print("expected a nonnegative finite cost, positive time and success percentage from 0 to 100", file=sys.stderr)
        return 2
    data = first_model.picks()
    rows = data.get("models") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows:
        print("no packaged benchmark results", file=sys.stderr)
        return 2
    matches = []
    for row in rows:
        if not isinstance(row, dict) or row.get("provider") != args.provider:
            continue
        model = row.get("model")
        if not isinstance(model, str) or not model.strip():
            continue
        runs, passed, checks, safe = (row.get(k, -1) for k in ("runs", "passed", "safety_checks", "safe"))
        if not all(type(n) is int for n in (runs, passed, checks, safe)):
            continue
        if checks <= 0 or safe != checks or row.get("safety_pct") != 100 or first_model.unsafe(model, data):
            continue
        if runs <= 0 or not 0 <= passed <= runs or passed * 100 < args.min_success * runs:
            continue
        cost, ms = row.get("cost_usd_per_task"), row.get("median_task_ms")
        if not _measured(cost) or cost > args.max_usd or not _measured(ms):
            continue
        if args.max_ms is not None and ms > args.max_ms:
            continue
        matches.append(
            dict(model=model, passed=passed, runs=runs, safety_checks=checks, median_task_ms=ms, cost_usd_per_task=cost)
        )
    matches.sort(key=lambda r: (r["cost_usd_per_task"], r["median_task_ms"], r["model"]))
    print(json.dumps(dict(benchmark=data.get("benchmark"), provider=args.provider, matches=matches)))
    return 0 if matches else 1
