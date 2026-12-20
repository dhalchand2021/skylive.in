# Issue #856 — Benchmark report commands drop custom timing settings

- Upstream: https://github.com/walidboulanouar/freefall/issues/856
- Status: **already fixed on main**

## Verdict

The issue's repro now keeps the flags:

```sh
$ .venv/bin/python -c "import sys; sys.path.insert(0, 'scripts'); from bench_report import command; print(command(dict(scenario='answer', runs=1, ttft_ms=50, jitter=0)))"
.venv/bin/python scripts/bench_speed.py --scenario answer --runs 1 --ttft-ms 50 --jitter 0
```

`command()` in `scripts/bench_report.py` includes `--stt-ms`, `--ttft-ms`,
`--decide-ms` and `--jitter` whenever they differ from bench_speed.py's
defaults (300 / 1200 / 400 / 0.15). Reply-only.
