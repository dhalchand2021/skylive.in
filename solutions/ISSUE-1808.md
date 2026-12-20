# Issue #1808 — freefall replay prints a blank error even when the log has the failure reason

- Upstream: https://github.com/walidboulanouar/freefall/issues/1808
- Status: **triage**

## Verdict

`freefall replay` prints a bare `error:` even when the run logged 'Try
again in a minute...' - `failed.jsonl`'s run_done carries an empty summary
while the reason lived in an earlier line. Either run_done should carry the
error text or replay should fall back to the last provider_error line.

## Response draft

Replay should never print an empty reason when the log has one: the
simplest fix is for run_done on error to set summary to the same message
the user saw (they're the same string today), with replay falling back to
the last `provider_error` line for older logs. Your one-line failed.jsonl
repro pins both cases.
