# ISSUE-2137: [bug] macOS: clicks on sidebar and buttons don't work; navigation via hotkey works

- **Upstream:** https://github.com/walidboulanouar/freefall/issues/2137
- **Status:** needs-platform
- **Dates:** reported 2026-12-17 (v0.3.0)

## Summary

Clicks — `click`, `press`, `type` on sidebar rows and buttons — do not
move the UI in the reporter's macOS app, while the same actions through
the hotkey/keyboard route do work.

## Findings

Click delivery on macOS goes through CGEvent mouse synthesis and the
accessibility tree target resolution; the keyboard path uses a different
event family. A split like that usually means (a) the synthesized click
lands at stale coordinates, or (b) the app under test ignores synthetic
mouse events (common with certain secure/event-flag-filtering windows)
while accepting real ones.

## Status: needs-platform

No macOS runtime here — the click path cannot be exercised at all.

## Next

Two probes on a Mac: `log --jsonl` while a `click` runs (does dispatch
report a target point, and does the client acknowledge the action?), and a
manual `cliclick`/`osascript` click at the same coordinates to see whether
*any* synthetic click lands. That splits "our coordinates" from "the app
filters synthetic events" in one step.
