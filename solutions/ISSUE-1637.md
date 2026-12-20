# Issue #1637 — Brain drops the current turn's command count when the planner stream fails

- Upstream: https://github.com/walidboulanouar/freefall/issues/1637
- Status: **triage**

## Verdict

Accounting bug: when the planner stream fails after lines of the current
turn already ran, the CLI summary and `run_done.commands` undercount (a
click in turn 1 is lost when the stream dies right after; two-turn runs
report only the first turn's count). The counting lives in the brain's
timing/run_done assembly; the reporter has an offline repro on 4ddb9ab.

## Response draft

The count should snapshot what the dispatcher actually sent for the turn
before the stream error path assembles run_done - i.e. count at dispatch
time, not at stream close. Your two-turn repro is exactly the regression
test; happy to review a PR that moves the counter to the dispatch hook.
