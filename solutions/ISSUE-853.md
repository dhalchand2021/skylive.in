# Issue #853 — macOS menu-bar popover can hide the command field or push the footer off screen

- Upstream: https://github.com/walidboulanouar/freefall/issues/853
- Status: **needs platform**

## Verdict

macOS bug: on a notched MacBook Air + external display the menu-bar
popover extends above the screen - header/command field clipped, footer
against the bottom edge. NSPopover/positioning code in the Swift app;
needs that hardware combination to reproduce and verify.

## Response draft

Popover placement has to clamp to the screen's visible frame (minus the
notch) instead of anchoring purely to the status item - `NSStatusItem`
button window + a manual clamp, or a custom panel. Needs a Mac contributor
with a notched display + second screen to verify the before/after.
