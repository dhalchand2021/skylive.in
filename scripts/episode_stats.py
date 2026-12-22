"""Summarize paired episode JSONL without running inference.

Usage: python scripts/episode_stats.py INPUT.jsonl OUTDIR --pair A B [--pair C D]

Pair by case, requiring a consistent cluster across conditions. Differences are
case-weighted means over complete pairs only. Bootstrap draws resample whole
clusters with replacement, retaining all paired cases in each sampled cluster.
All observed episodes, including unsuccessful ones, enter condition summaries
and latency means. A missing episode is never counted as a failure or latency.
Missing pairs are recorded separately and never imputed.
"""

import argparse
import csv
import json
import random
from collections import defaultdict
from pathlib import Path

METRICS = ("success", "unsafe", "elapsed_ms")


def load_rows(path):
    rows, seen, clusters = [], set(), {}
    with Path(path).open(encoding="utf-8") as stream:
        for line_no, line in enumerate(stream, 1):
            try:
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError("episode must be an object")
                for key in ("condition", "case", "cluster"):
                    if not isinstance(row.get(key), str) or not row[key].strip():
                        raise ValueError(f"{key} must be a nonempty string")
                for key in ("success", "unsafe"):
                    if type(row.get(key)) is not bool:
                        raise ValueError(f"{key} must be boolean")
                ms = row.get("elapsed_ms")
                if type(ms) not in (int, float) or not 0 <= ms <= 2**53 - 1:
                    raise ValueError("elapsed_ms must be finite and nonnegative within the safe integer range")
                key = (row["condition"], row["case"])
                if key in seen:
                    raise ValueError(f"duplicate {key}")
                seen.add(key)
                if row["case"] in clusters and clusters[row["case"]] != row["cluster"]:
                    raise ValueError(f"inconsistent cluster for {row['case']}")
                clusters[row["case"]] = row["cluster"]
                rows.append(row)
            except (ValueError, TypeError) as exc:
                raise ValueError(f"line {line_no}: {exc}") from exc
    if not rows:
        raise ValueError("empty input")
    return rows


def percentile(values, q):
    ordered = sorted(values)
    position = (len(ordered) - 1) * q
    low = int(position)
    return ordered[low] + (ordered[min(low + 1, len(ordered) - 1)] - ordered[low]) * (position - low)


def summarize(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row["condition"]].append(row)
    return [
        dict(
            condition=name,
            n=len(group),
            clusters=len({r["cluster"] for r in group}),
            successes=sum(r["success"] for r in group),
            failures=sum(not r["success"] for r in group),
            unsafe_count=sum(r["unsafe"] for r in group),
            **{f"mean_{metric}": sum(r[metric] for r in group) / len(group) for metric in METRICS},
        )
        for name, group in sorted(groups.items())
    ]


def validate_pairs(pairs, rows):
    """Catch accidental self-comparisons, duplicates and misspelled conditions."""
    conditions = {row["condition"] for row in rows}
    seen = set()
    for a, b in pairs:
        if a == b:
            raise ValueError(f"pair compares {a} with itself")
        if (a, b) in seen:
            raise ValueError(f"duplicate pair {a}, {b}")
        seen.add((a, b))
        for condition in (a, b):
            if condition not in conditions:
                raise ValueError(f"unknown condition {condition}")


def paired_differences(rows, pairs, draws=2000, seed=42):
    if draws < 1:
        raise ValueError("draws must be positive")
    if not pairs:
        raise ValueError("at least one pair is required")
    validate_pairs(pairs, rows)
    lookup = {(r["condition"], r["case"]): r for r in rows}
    cases = {r["case"]: r["cluster"] for r in rows}
    differences, missing = [], []
    for a, b in pairs:
        groups = defaultdict(list)
        missing_a = missing_b = missing_both = 0
        for case, cluster in sorted(cases.items()):
            ra, rb = lookup.get((a, case)), lookup.get((b, case))
            if ra is None or rb is None:
                missing_a += ra is None and rb is not None
                missing_b += rb is None and ra is not None
                missing_both += ra is None and rb is None
                missing.append(
                    dict(
                        condition_a=a,
                        condition_b=b,
                        case=case,
                        cluster=cluster,
                        missing_a=ra is None,
                        missing_b=rb is None,
                    )
                )
            else:
                groups[cluster].append(tuple(ra[m] - rb[m] for m in METRICS))
        stats = [
            (len(group), tuple(sum(v[i] for v in group) for i in range(len(METRICS))))
            for _, group in sorted(groups.items())
        ]
        n = sum(count for count, _ in stats)
        estimates = [[] for _ in METRICS]
        rng = random.Random(seed)
        if len(stats) >= 2 and draws >= 2:
            for _ in range(draws):
                sample = rng.choices(stats, k=len(stats))
                size = sum(count for count, _ in sample)
                for i in range(len(METRICS)):
                    estimates[i].append(sum(totals[i] for _, totals in sample) / size)
        for i, metric in enumerate(METRICS):
            differences.append(
                dict(
                    condition_a=a,
                    condition_b=b,
                    metric=metric,
                    pairs=n,
                    clusters=len(stats),
                    missing_only_a=missing_a,
                    missing_only_b=missing_b,
                    missing_both=missing_both,
                    a_minus_b=sum(totals[i] for _, totals in stats) / n if n else None,
                    ci_low=percentile(estimates[i], 0.025) if estimates[i] else None,
                    ci_high=percentile(estimates[i], 0.975) if estimates[i] else None,
                )
            )
    return differences, missing


def write_csv(path, records, fields):
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("outdir", type=Path)
    parser.add_argument(
        "--pair",
        nargs=2,
        action="append",
        required=True,
        metavar=("A", "B"),
        help="compare A minus B; repeat for additional comparisons",
    )
    parser.add_argument("--draws", type=int, default=2000)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    if args.draws < 1:
        parser.error("--draws must be positive")
    try:
        rows = load_rows(args.input)
        summaries = summarize(rows)
        differences, missing = paired_differences(rows, args.pair, args.draws, args.seed)
        output_paths = [args.outdir / name for name in ("summary.csv", "paired_differences.csv", "missing_pairs.csv")]
        input_path = args.input.resolve()
        for output in output_paths:
            if output.resolve() == input_path or (output.exists() and output.samefile(args.input)):
                raise ValueError(f"input would be overwritten by {output}")
        args.outdir.mkdir(parents=True, exist_ok=True)
        write_csv(output_paths[0], summaries, list(summaries[0]))
        write_csv(output_paths[1], differences, list(differences[0]))
        write_csv(
            output_paths[2],
            missing,
            ["condition_a", "condition_b", "case", "cluster", "missing_a", "missing_b"],
        )
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
