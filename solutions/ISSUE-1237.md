# Issue #1237 — macOS: "Voice stays on this Mac: Live is off" error is misleading when an on-device speech model is selected

- Upstream: https://github.com/walidboulanouar/freefall/issues/1237
- Status: **needs platform**

## Verdict

macOS UX bug: with an on-device speech model selected, turning on Live
fails with 'Voice stays on this Mac: Live is off' while the same-named
toggle in Settings > Voice is already on - the message points at the wrong
setting (the one actually blocking Live is Speech recognition > Understand
speech). Copy/navigation fix in the Swift app; needs macOS to verify.

## Response draft

The message conflates two different toggles - it should name (and deep
link to) the Speech recognition switch that's actually off, not repeat the
already-on 'Voice stays on this Mac' row. A one-line copy change plus
opening the right Settings pane; needs a Mac contributor to verify the
navigation.
