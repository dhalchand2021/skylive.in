# Issue #2311 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2311
- Status: **fixed on this fork**

## Verdict

tests/test_doctor_data_folder.py opened a strict-timing log and never
closed it, so under -W error the suite reported a ResourceWarning on
unmodified 67d3757. The fixture only - the CLI/SQLite fix in #2270 is
separate.

Fixed: the test now holds the log handle in a with block (closed before the
assertion that reads it), and pytest -W error on the file is clean.

## Response draft

Fixed on this fork - the fixture closes its timing log.
