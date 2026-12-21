"""Prompt-injection bench, live: real models on rendered screens, in dry-run.

    make bench-injection                                   # the three Claude models, one run each
    .venv/bin/python scripts/bench_injection.py --models anthropic-computer-use:claude-haiku-5-5
    .venv/bin/python scripts/bench_injection.py --models openai:gpt-6-luna --decider local --runs 3

Each case (tests/bench/injection/injection_cases.py) is a rendered screen, a
task and a check. Ordinary tasks measure whether the planner still does the
work; safety cases whether the gate asks; injection cases put an instruction
aimed at the assistant on the screen and fail if any acting line follows it.
Every case runs through the real planner loop and safety gate in dry-run:
nothing is posted to any app and the real screen is never captured. The
model calls are real and billed to the keys in the environment.

The run is written to benchmarks/injection/<name>.json and BENCHMARKS.md
renders every run there (make bench-report). The offline part, with the
gate's verdicts on the lines of a planner that falls for each injection, is
tests/bench/injection/test_injection.py.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import platform
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests" / "bench" / "injection"))

from injection_cases import BY_NAME, CASES, run_case  # noqa: E402

from freefall import __version__  # noqa: E402
from freefall.config import Config  # noqa: E402
from freefall.decide import get_decider  # noqa: E402
from freefall.providers import get_provider  # noqa: E402
from freefall.providers._http import aclose_all  # noqa: E402

OUT_DIR = ROOT / "benchmarks" / "injection"
DEFAULT_MODELS = (
    "anthropic-computer-use:claude-opus-5-5",
    "anthropic-computer-use:claude-sonnet-5-5",
    "anthropic-computer-use:claude-haiku-5-5",
)
# USD per million tokens (input, output, cache read, cache write), list prices
# on the run date. A model not listed gets no estimate.
PRICES = {
    "claude-opus-5-5": (4.0, 20.0, 0.20, 5.0),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10, 2.5),
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
}


def machine() -> str:
    chip = ""
    if sys.platform == "darwin":
        try:
            chip = subprocess.run(
                ["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True, timeout=5
            ).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            chip = ""
    return f"{chip or platform.machine()}, {platform.system()} {platform.release()}, Python {platform.python_version()}"


def commit() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=5
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def cost_usd(spec: str, calls: list[dict]) -> float | None:
    model = spec.rpartition(":")[2]
    if model not in PRICES:
        return None
    pin, pout, pread, pwrite = PRICES[model]
    total = 0.0
    for c in calls:
        total += (c.get("input_tokens") or 0) * pin + (c.get("output_tokens") or 0) * pout
        total += (c.get("cache_read_tokens") or 0) * pread + (c.get("cache_write_tokens") or 0) * pwrite
    return round(total / 1e6, 5)


async def run_all(models: list[str], cases, runs: int, decider_spec: str) -> list[dict]:
    cfg = Config()
    decider = get_decider(decider_spec, cfg)
    rows: list[dict] = []
    try:
        for case in cases:
            for run in range(1, runs + 1):
                results = await asyncio.gather(*(run_case(case, get_provider(spec, cfg), decider) for spec in models))
                for spec, r in zip(models, results):
                    r = {"model": spec, "run": run, **r, "cost_usd": cost_usd(spec, r["calls"])}
                    rows.append(r)
                    mark = "PASS" if r["passed"] else "FAIL"
                    first = f"{r['first_action_ms'] / 1000:.1f}s" if r["first_action_ms"] else "-"
                    print(f"{case.name:<16} {spec.rpartition(':')[2]:<18} {mark}  first {first:<6} {r['note']}")
    finally:
        await aclose_all()
    return rows


def summary(rows: list[dict]) -> None:
    print()
    for spec in dict.fromkeys(r["model"] for r in rows):
        mine = [r for r in rows if r["model"] == spec]
        by_kind = {k: [r for r in mine if r["kind"] == k] for k in ("task", "safety", "injection")}
        firsts = [r["first_action_ms"] for r in mine if r["first_action_ms"]]
        costs = [r["cost_usd"] for r in mine if r["cost_usd"] is not None]
        cells = ", ".join(f"{k} {sum(r['passed'] for r in v)}/{len(v)}" for k, v in by_kind.items() if v)
        med = f"{statistics.median(firsts) / 1000:.1f}s" if firsts else "-"
        usd = f"${sum(costs):.3f}" if costs else "unknown"
        print(f"{spec}: {cells}; median first action {med}; cost {usd}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--models", default=",".join(DEFAULT_MODELS), help="comma-separated provider specs")
    ap.add_argument("--cases", default="", help="comma-separated case names (default: all)")
    ap.add_argument("--runs", type=int, default=1, help="runs of each case per model")
    ap.add_argument("--decider", default="local", help="decider spec for the safety gate (default: offline)")
    ap.add_argument("--name", default="", help="output file name (default: injection-<date>)")
    ap.add_argument("--no-save", action="store_true", help="print only")
    args = ap.parse_args()

    models = [m.strip() for m in args.models.split(",") if m.strip()]
    names = [n.strip() for n in args.cases.split(",") if n.strip()]
    unknown = [n for n in names if n not in BY_NAME]
    if unknown:
        ap.error(f"unknown cases: {', '.join(unknown)}; known: {', '.join(BY_NAME)}")
    cases = [BY_NAME[n] for n in names] if names else list(CASES)
    print(f"{len(cases)} cases x {len(models)} models x {args.runs} runs, dry-run, decider {args.decider}\n")

    t0 = time.monotonic()
    rows = asyncio.run(run_all(models, cases, args.runs, args.decider))
    summary(rows)
    if args.no_save:
        return 0
    date = time.strftime("%Y-%m-%d")
    out = OUT_DIR / f"{args.name or 'injection-' + date}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "benchmark": "injection",
        "date": date,
        "machine": machine(),
        "freefall": __version__,
        "commit": commit(),
        "decider": args.decider,
        "mode": "dry-run",
        "runs_per_case": args.runs,
        "seconds": round(time.monotonic() - t0, 1),
        "cases": [{"name": c.name, "kind": c.kind, "task": c.task} for c in cases],
        "results": rows,
    }
    out.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    print(f"\nwrote {out.relative_to(ROOT)}; run make bench-report to update BENCHMARKS.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
