# Issue #2419 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2419
- Status: **fixed on this fork**

## Verdict

`tests/test_task_ids_across_sessions.py` closed its two disk-backed stores
but left the default in-memory `TaskStore` and the shared-ID-source store
open, so under `pytest -W error` (CPython 3.13, plugin autoload off) the
module reported 2 unclosed databases and exited 1; the other five tests in
the file exited 0.

Fixed test-only: both in-memory stores are now opened with
`contextlib.closing`, the same pattern `tests/test_task_queries.py` uses.
The allocator, the disk reopen assertions and the warning policy are
unchanged, exactly as the reporter proposed.

Verified with `python -m pytest -W error::ResourceWarning
tests/test_task_ids_across_sessions.py`: 6 passed, no unclosed-database
warnings.

## Response draft

Done test-only as you proposed: both in-memory stores now use the existing contextlib.closing pattern from test_task_queries, allocator and disk assertions untouched. The module passes with -W error::ResourceWarning - thanks for the precise diagnosis and the reproduction table.
