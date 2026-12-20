# Issue #1611 — bench live sends audio before capture would finish and pads a short final packet

- Upstream: https://github.com/walidboulanouar/freefall/issues/1611
- Status: **triage**

## Verdict

Bench precision issue: `Bench.stream_audio` hands each packet at the
start of its 40 ms interval and waits a full interval even for a short
final packet, padding the tail - affects Live vs push-to-talk bench modes
differently. Benchmark-harness fix in `src/freefall/bench_live.py`; needs
the reporter's timing harness to verify - bench-only, no user-facing
path.

## Response draft

Fair catch - the bench should schedule each packet at its timestamp and
send the short final packet immediately rather than padding a full
interval. Since it only affects measurement, it's low priority, but the
fix is contained to Bench.stream_audio; if you have the timing harness
that caught it, a PR with the before/after numbers would be easy to land.
