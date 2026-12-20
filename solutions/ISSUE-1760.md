# Issue #1760 — tasks.sqlite is world-readable, and the data folder can start out as 0755

- Upstream: https://github.com/walidboulanouar/freefall/issues/1760
- Status: **fixed on this branch**

## Verdict

Confirmed: `TaskStore` opened `tasks.sqlite` under the default umask
(0644 typical), and only `serve` tightened the data folder - `freefall run`
could start with a world-readable database of what the user typed.

Fixed on this branch (commit `1bcbf01`): `src/freefall/tasks/__init__.py`
now creates the data folder 0700 and the database 0600, and tightens both
when an older build left them wider. Test:
`tests/test_data_dir.py::test_task_store_creates_a_private_db_and_folder`
(pre-existing wide folder + wide db are both tightened).

## Response draft

Fixed: the task database is created 0600 inside a 0700 folder, and
existing wider files are tightened the first time TaskStore opens - so
`freefall run` is as private as `serve`. Existing databases keep their
contents; only the modes change. Thanks for the precise umask analysis.
