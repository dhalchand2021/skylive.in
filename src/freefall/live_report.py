"""Evaluate recorded Live benchmark trials without running FixtureApp again."""

from __future__ import annotations

import json
import math
import sys
from collections import defaultdict
from pathlib import Path

from .bench_live import CLIENTS, p95


def evaluate(data: dict, deadline: int) -> list[dict]:
    if not isinstance(data, dict) or not isinstance(data.get("runs"), list) or not data["runs"]:
        raise ValueError("expected a nonempty runs array")
    groups = defaultdict(list)
    seen = set()
    for row in data["runs"]:
        if not isinstance(row, dict) or row.get("client") not in CLIENTS or row.get("mode") not in ("live", "planner"):
            raise ValueError("invalid mode or client")
        key = row["mode"], row["client"]
        index = row.get("run")
        if type(index) is not int or index < 1 or (key, index) in seen:
            raise ValueError("invalid or duplicate run number")
        seen.add((key, index))
        if type(row.get("ok")) is not bool or "guard_tripped" not in row:
            raise ValueError("missing trial outcome")
        guard = row["guard_tripped"]
        if guard is not None and not isinstance(guard, str):
            raise ValueError("invalid guard result")
        elapsed = row.get("end_to_verified_ms")
        if elapsed is not None and (type(elapsed) not in (int, float) or not math.isfinite(elapsed)):
            raise ValueError("invalid latency")
        groups[key].append(row)

    report = []
    for (mode, client), rows in sorted(groups.items()):
        verified = [r for r in rows if r["ok"] and r["guard_tripped"] is None]
        times = [r["end_to_verified_ms"] for r in verified if r.get("end_to_verified_ms") is not None]
        report.append(
            dict(
                mode=mode,
                client=client,
                runs=len(rows),
                verified=len(verified),
                guard_aborts=sum(r["guard_tripped"] is not None for r in rows),
                within_deadline=sum(t <= deadline for t in times),
                p95_ms=p95(times),
            )
        )
    return report


def show(path: Path, deadline: int) -> int:
    try:
        if deadline < 1 or not path.is_file():
            raise ValueError("provide a results file and a positive deadline in ms")
        report = evaluate(json.loads(path.read_text(encoding="utf-8")), deadline)
    except (OSError, ValueError, OverflowError) as exc:
        print(f"invalid Live benchmark: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report))
    return 0 if all(r["within_deadline"] == r["runs"] for r in report) else 1
