# Issue #955 — Benchmark comparisons treat unrecorded model frame counts as zero

- Upstream: https://github.com/walidboulanouar/freefall/issues/955
- Status: **fixed on this branch**

## Verdict

Real: `scripts/bench_report.py`'s `changes()` averaged `r.get("model_frames",
0)`, so runs that never recorded the metric were counted as 0 frames — the
comparison claimed an increase the data cannot establish (`0.0 before, 4.0
now` where the table shows a dash), and mixed data averaged wrong (1.3
instead of 2.0).

## Fix

`changes()` now averages only runs that recorded the key, and prints
`unavailable` when a side has no recordings at all:

```python
def mean(rs):
    vals = [r[key] for r in rs if key in r]
    return sum(vals) / len(vals) if vals else None
```

## Test

`tests/test_bench_report.py`:
- `test_model_frames_comparison_never_counts_unrecorded_runs_as_zero`
- `test_model_frames_comparison_averages_only_recorded_runs`
