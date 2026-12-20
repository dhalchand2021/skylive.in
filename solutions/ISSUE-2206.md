# ISSUE-2206: [bug] README: roadmap is outdated

- **Upstream:** https://github.com/walidboulanouar/freefall/issues/2206
- **Status:** fixed
- **Dates:** reported 2026-12-17 (v0.3.0), fix here same day

## Summary

The README's Roadmap still lists "Published latency benchmarks" as a
to-do, while `BENCHMARKS.md` — linked from the README — exists with real
numbers. The roadmap also does not point contributors at #165.

## Fix (here)

- Dropped the benchmarks bullet (shipped).
- Added a line linking the [contributor roadmap](https://github.com/walidboulanouar/freefall/issues/165)
  as the home of planned areas and `good first issue` work.

## For the reporter

Landing this against upstream means touching the README there; the edit
is two lines and rides the same index commit as the rest of this sweep.
