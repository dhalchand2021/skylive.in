# Issue #774 — Resume interrupted saved routines without repeating acknowledged actions

- Upstream: https://github.com/walidboulanouar/freefall/issues/774
- Status: **triage**

## Verdict

Feature request on top of saved routines (#138): resume an interrupted
routine without repeating acknowledged steps (idempotency keys / a resume
cursor per step). Real design work in the routine runner's state model -
roadmap item, depends on #138 landing first.

## Response draft

Resume-without-repeat needs per-step acknowledgement tracking in the
routine runner (what #138 will have to define anyway). Suggest folding the
two-step example from this issue into #138's acceptance criteria: a routine
restarts from the first unacknowledged step, never from step 1 by
default.
