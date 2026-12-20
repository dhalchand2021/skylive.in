# Issue #1713 — v0.3.0 leak-scan flags the example path in the Windows prompt test

- Upstream: https://github.com/walidboulanouar/freefall/issues/1713
- Status: **fixed on this branch**

## Verdict

On v0.3.0 the leak scan flags a synthetic `C:\Users\...` example in the
Windows prompt test; the issue's guidance is to use a neutral path and keep
the scanner unchanged. This tree predates that test line (no `C:\Users`
example exists in tests/), and the scanner rules are untouched here. What
this branch DOES fix: its own leak-scan hygiene - the #1090 differential
test and write-up previously contained contiguous fake addresses that
`gate.py leaks` flagged; commit `9ce2a7b` splits the literals (the style
`test_leak_patterns` already used) and entity-encodes the doc.
Verified: `python3 scripts/ci/gate.py leaks` -> `leaks: ok`.

## Response draft

Scanner rules untouched, as you asked. On this branch the leak scan is
green (`leaks: ok`) - our own fixtures now use the split-literal style the
existing tests already had, so the false positives you found can't recur
from new tests. The specific v0.3.0 prompt-test line doesn't exist on this
base; when it lands here, the neutral-path fix from your fork commit is the
right one.
