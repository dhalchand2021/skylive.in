# Issue #1090 — gate.py secret scan hangs on long lines: quadratic EMAIL.finditer

- Upstream: https://github.com/avinashzz/freefall/issues/1090
- Status: **fixed on this fork** (scanner rewritten linear; verified `leaks()` output byte-identical)

## Symptom (reporter)

"gate.py secret scan hangs on long lines" — `EMAIL.finditer` re-solves the local part at every
position inside long word runs, so time grows quadratically with line length (the parity fixtures
carry multi-megabyte lines; ~minutes per file).

## Fix — `_emails(line)` replaces `EMAIL.finditer(line)` in `leaks()`

`scripts/ci/gate.py`:

```python
def _emails(line: str) -> list[re.Match[str]]:
    """The same non-overlapping matches `EMAIL.finditer(line)` yields, in time
    linear in `len(line)`: only local parts that end at an `@` are tried, so a
    long word run with no `@` costs one scan instead of a retry at every
    character (#1090 — the parity fixtures carry multi-megabyte lines and the
    old scan spent minutes in EMAIL.finditer)."""
    out: list[re.Match[str]] = []
    cursor = 0
    while True:
        at = line.find("@", cursor)
        if at < 0:
            return out
        start = at
        while start > 0 and (line[start - 1].isalnum() or line[start - 1] in "_.+-"):
            start -= 1
        # Start at the local part's beginning, but never before the previous
        # match: finditer keeps non-overlapping semantics, including addresses
        # that begin right where the last match ended.
        m = EMAIL.match(line, max(start, cursor))
        if m is not None:
            out.append(m)
            cursor = m.end()
        else:
            # No valid start at or after the cursor can reach this @ (the
            # local part cannot cross it), so skip past it.
            cursor = at + 1
```

`leaks()` now iterates `_emails(line)` instead of `EMAIL.finditer(line)`.

### Why it is exactly finditer's result

- Only local parts that end at an `@` can match, so a failed local part never misses a match.
- The regex itself cannot span an `@`, so once a local part fails starting at or after `cursor`,
  no later start can reach that `@` either — skipping to `at + 1` is safe.
- Matching starts at the run's real beginning but clamps to `cursor`, which reproduces
  finditer's non-overlapping rule: `a&#64;b.com c&#64;y.com` (next match starts exactly at the cursor),
  `a&#64;b.com+c&#64;y.com` (cursor lands inside the next local part) and `a&#64;b.com&#64;c.com`
  (overlapping candidate skipped, as finditer skips it) all behave identically.

## Verification

- `python3 scripts/ci/gate.py leaks` before vs after the patch: **byte-identical output**
  (exit 0, `leaks: ok`), runtime **~50 s → 0.55 s** on this machine (system Python 3.11.2,
  which is also where the possessive-quantifier bug bites).
- `tests/test_ci_gate.py::test_email_scan_matches_finditer_and_scales_linearly`:
  3000 seeded-random strings compared against `EMAIL.finditer` span-for-span, six targeted
  cursor/overlap cases, and a 2,000,100-character no-`@` run asserted under 1 second
  (the old scan needs minutes there).
- Full test suite: exit 0.
