# Issue #1804 — macOS: confirmation pill overflows on long summaries and clicking Now can trigger takeover (Paused)

- Upstream: https://github.com/walidboulanouar/freefall/issues/1804
- Status: **needs platform**

## Verdict

macOS Drive: the confirmation pill overflows on long summaries (Cancel/
Now pushed off screen) and tapping Now can trigger a takeover while
Paused. SwiftUI layout + interaction fix in BuddyViews.swift; needs
macOS.

## Response draft

Two fixes: clamp the summary to a couple of lines with truncation (the
full text stays in History), and treat the pill's own buttons as
Freefall UI so pressing Now doesn't count as user takeover - same exclusion
the popover already uses. Needs a Mac contributor; a snapshot test of a
long summary would pin the layout.
