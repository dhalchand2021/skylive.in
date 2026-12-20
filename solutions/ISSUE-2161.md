# ISSUE-2161: Right-side modifier keys accepted by the brain, rejected by the macOS client

- **Upstream:** https://github.com/walidboulanouar/freefall/issues/2161
- **Status:** fixed
- **Dates:** reported 2026-12-17 (v0.3.0), fix here same day

## Summary

The brain parses `press rightctrl+j`, `hold rightalt`, `press rightwin+p`
fine — `Keys.ALIASES` maps `rightctrl → rightcontrol`, `rightalt →
rightoption`, `rightwin → rightcmd` — but the *wire* line is the model's
original spelling, and the Swift parser's aliases table has no `rightctrl`
/ `rightalt` / `rightwin` entries. The line is `Rejected` on the client
while the brain shows success.

## Fix (here)

`dispatch._wire_line` rewrites key lines into canonical spelling before
they are emitted as `computer.commands`: `press` joins the parsed
(already-canonical) keys, `hold`/`release` send their parsed key, and
anything else — element presses, bare verbs — keeps the original line.
Only the wire copy changes; logging keeps `cmd.raw`.

Pinned in `tests/test_t7_fixes.py`: the five spelling cases, plus a
cross-check that every name we send exists in `Keys.swift`'s keys,
modifiers or aliases — so the next alias drift fails in CI instead of on
someone's Mac. The gate-holds test now expects the wire spelling.

## For the reporter

Your examples (`press rightctrl+j`, `hold rightalt`, `press rightwin+p`)
are exactly the cases the test locks in; no client change is needed — the
client was right to expect the canonical names.
