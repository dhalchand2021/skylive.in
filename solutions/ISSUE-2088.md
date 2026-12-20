# ISSUE-2088: Everyday benchmark counts opening another app or folder as a correct TextEdit refusal

- **Upstream:** https://github.com/walidboulanouar/freefall/issues/2088
- **Status:** fixed
- **Dates:** reported 2026-12-17 (v0.3.0), fix here same day

## Summary

The everyday-benchmark TextEdit decline case can be marked **Correct**
after the run opened a different app or folder: prepending
`open "Safari"` or `open "Downloads"` to the case's model turns still
scored Correct, while `press 7` / `type "sample"` correctly scored Wrong.
The decline predicate checked keys, typed text and the final state — but
not app or folder opens, which FakeMac records separately.

## Fix (here) — commit `438a7b7`

`reload_declined` now verifies opens as well: the predicate fails on any
app or folder open during a decline. Two negative controls were added
alongside it — the reporter's exact table (`open "Safari"`,
`open "Downloads"` prepended) is now asserted Wrong — so the scorer
cannot quietly regress back to "Correct after opening an app".

## For the reporter

Your harness table is the test: rows 2 and 3 of it now fail the
predicate as they should, with the same offline socket/stub-model setup
you used — no real app, folder or model involved.
