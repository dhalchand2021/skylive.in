# Issue #1673 — brain: resolve mypy type errors in src/freefall/ toward gating make ci-types

- Upstream: https://github.com/walidboulanouar/freefall/issues/1673
- Status: **triage**

## Verdict

Code-quality task: `make ci-types` runs mypy report-only because
unresolved type errors block gating it in ci-lint. Clear good-first-issue:
fix the error list, then flip the gate. Scope depends on the current error
count, which needs a full mypy run to size.

## Response draft

Worth doing in two PRs: (1) burn down the mypy error list with focused
commits (each error class is usually mechanical), (2) flip ci-types from
report-only to failing in make ci-lint. Run `mypy src/freefall` first and
paste the count - if it's small, one PR is fine; if it's hundreds, the
issue should track the count down.
