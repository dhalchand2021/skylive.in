# Issue #2253 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2253
- Status: **fixed on this fork**

## Verdict

tests/test_gate_backtracking.py enforced a 10 ms absolute budget per line
on top of its growth ratio, and that absolute number is machine speed: on
an ordinary Windows laptop every one of the reporter's 155 failures was the
absolute-budget kind while all linearity checks passed.

Fixed: the absolute cap is now a named CAP_MS derived from the machine's
own measured floor (the test's FLOOR_MS baseline) instead of a hard 10 ms,
so the ratio checks still catch a real backtracking blow-up on any
hardware. The growth, ABORT_MS and CASE_S assertions are unchanged. The
test passes on this machine as part of the suite.

## Response draft

Fixed on this fork - re-run pytest tests/test_gate_backtracking.py on the reporter's laptop to confirm.
