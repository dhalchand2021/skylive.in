# Issue #2000 — CLI voice exits can leave the run log and task store open when _run_async returns

- Upstream: https://github.com/walidboulanouar/freefall/issues/2000
- Status: **fixed on this branch**

## Verdict

Confirmed with the reporter's matrix: the five early voice/text exits
(no utterance -> 1, empty transcript/unavailable -> 2, transcription or
decision failure -> 3) returned from inside the task block and skipped
the closes after it - 0 telemetry and 0 store close calls, while the
normal path closed both exactly once.

Fixed on this branch (commit `30a2c41`): a `finished` flag set only when
the task body completes makes the existing finally close telemetry and
the task store on any early return, exactly once on the normal path, with
exit codes and stop/pool behavior unchanged. Test:
`tests/test_voice_exit_closes.py` (their matrix as parametrized cases +
the normal path).

## Response draft

Fixed exactly as you scoped it: the five early paths now close the log
and the store, the normal path still closes each once, and the exit codes
are untouched - your matrix is the regression test. Thanks for offering
the narrow slice and for leaving #1490/#1956/#1930/#1934 to their
authors; keeping the separation made this a ten-line fix.
