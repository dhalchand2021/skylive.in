# ISSUE-2173: Freefall Windows crashes with KeyError 'cmd_id' when a plan ends with draw/stroke lines

- **Upstream:** https://github.com/walidboulanouar/freefall/issues/2173
- **Status:** needs-platform
- **Dates:** reported 2026-12-17 (v0.3.0)

## Summary

On Windows, a turn whose plan ends in `draw`/`stroke` lines crashes the
brain with `KeyError: 'cmd_id'` (Rust client command bookkeeping), while
text-only plans survive.

## Findings

`cmd_id` is the session's per-command correlation key: every
`computer.commands` item carries one, and the client acknowledges with it.
A KeyError on `cmd_id` means some path looked the id up for a line that
never got one — on Windows the draw/stroke flow goes through a different
completion (the Rust sidecar's acknowledgement), which is where the
missing entry would surface.

## Status: needs-platform

The crash is in the Windows client stack (Rust sidecar + UIA) — no cargo
and no Windows runtime here, so the traceback's frame cannot be read, let
alone fixed.

## Next

Attach the full traceback (which frame raises: Rust panic or Python
`KeyError`?) and a `log --jsonl` from the failing turn. If it is the
Python side, the missing `cmd_id` registration for a trailing
draw/stroke line is a small fix — but it must land with a test that runs
the same plan shape on the shared harness.
