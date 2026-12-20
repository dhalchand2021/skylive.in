# Issue #2283 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2283
- Status: **triage**

## Verdict

Flaky-suite report: tests/bench/everyday_requests/ is inside the default
pytest run (pyproject.toml testpaths = ["tests"]), CI runs plain
python -m pytest on windows-latest, and on the reporter's machine a
different case fails most runs - the bench asserts real timing
characteristics on shared CI hardware.

Sketch of a fix (not applied here; the right call is a maintainer one):
mark the timing-sensitive assertions with a pytest marker/env gate so CI
runs the cases but not the wall-clock budgets, or move the bench to its own
workflow. The everyday cases themselves are deterministic (#2315's
calculator control is in the same file and is deterministic).

## Response draft

Triage - the bench needs either a CI budget exemption or its own workflow; sketch above, maintainer to pick.
