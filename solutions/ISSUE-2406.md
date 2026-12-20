# Issue #2406 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2406
- Status: **fixed on this fork**

## Verdict

Two ID-handling holes in the shared event handler, both reproduced offline
by the reporter:

- `task.finish`/`task.dismiss` with numeric `task_id` 12345.75 marked task
  **12345** done - the handler called `int()` before the lookup, so a
  fractional id silently truncated onto a real task (and `True` onto task 1).
- `Session.call("task_status", id=9223372036854775808)` raised
  `OverflowError` from SQLite: an id just past the INTEGER range never took
  the usual unknown-task path.

Fixed in src/freefall/server/session.py with one `_lookup_task` gate used by
all three event operations and by `task_status`: decimal strings of ASCII
digits (bounded before conversion) and plain ints in `0 < id < 2**63`
resolve; everything else - fractional, bool, sign/space/underscore forms,
out-of-range - reads as an unknown task, so the current task is never
stopped or modified and SQLite never sees an oversized INTEGER. Integer ids
and decimal strings keep working; ID allocation and task lifecycle are
untouched. The wire expectation is noted in protocol/README.md.

Tests in tests/test_task_updates.py: a parametrized grid of bad ids across
`task.activate`/`task.dismiss`/`task.finish` raises "unknown task" without
stopping, starting or completing anything, and `task_status` treats
out-of-range ids as absent while a decimal-string finish still lands.

The reporter's upstream PR #2407 carries the same fix.

## Response draft

Fixed: one lookup gate now validates task ids from the wire - fractional, boolean and out-of-range values are unknown tasks (no truncation onto a real id, no SQLite OverflowError), integer and decimal-string ids keep working, and the current task is never touched. Covered by a parametrized test across all three event operations plus task_status.
