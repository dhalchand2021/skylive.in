# ISSUE-2200: Warnings-as-errors run fails: unclosed `sqlite3.Connection` in `test_mcp_task_outcome`

- **Upstream:** https://github.com/walidboulanouar/freefall/issues/2200
- **Status:** fixed
- **Dates:** reported 2026-12-17 (v0.3.0), fix here same day

## Summary

Three direct-`TaskStore()` tests never call `store.close()`; under `python
-W error` each unclosed connection is a `ResourceWarning` at teardown, so
`pytest -W error::ResourceWarning` exits 1 — even though the tests pass
normally.

## Fix (here)

`tests/test_mcp_task_outcome.py`: `store.close()` at the end of the three
tests that open their own store (the failed-`next_id` test, the
second-task-without-activate test, the activate-queues test). The stores
in the fixture-based tests already close through the fixture.

Pinned by running the file under `-W error` in this branch: all 11 tests
pass with warnings as errors.
