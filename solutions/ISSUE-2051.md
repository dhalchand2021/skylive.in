# ISSUE-2051: `open "/System/Applications/TextEdit.app"` fails with `open_not_found` and a misleading hint

- **Upstream:** https://github.com/walidboulanouar/freefall/issues/2051
- **Status:** fixed
- **Dates:** reported 2026-12-17 (v0.3.0), fix here same day

## Summary

`open` with a full path to an app bundle fails with `open_not_found`, and
the planner is told "no app or folder has that name on this computer" —
wrong and unhelpful: the app exists, and refusing paths to apps is
*deliberate* (a path only opens a plain folder). The misleading hint cost
the reporter a turn and the run died of turn exhaustion.

## Fix (here) — commit `b35de3e`

`recoverable()` now sees the refused line. The deliberate folder-only
refusal of `open "/System/Applications/TextEdit.app"` gets an honest
hint — *"a path opens only a folder; to open an app, write its name"* —
instead of the generic not-found message that sent the planner retrying
paths until the run died. (The same commit made the per-turn background
hint per-platform; that half is recorded in ISSUE-2113.md.)

## For the reporter

Your diagnosis was exactly right: the refusal was intentional, the error
code and hint were not. With this fix the planner is told what the rule
actually is on the first miss, so `open "TextEdit"` lands next turn.
