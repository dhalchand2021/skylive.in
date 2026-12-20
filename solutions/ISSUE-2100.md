# Issue #2100 — macOS Settings pane headings overlap controls while scrolling

- Upstream: https://github.com/walidboulanouar/freefall/issues/2100
- Status: **needs platform**

## Verdict

Settings window: rows scroll behind the transparent pane heading
(General pane, short window) - all seven panes should keep a readable
heading. Related: #2098 already proposes the heading inside the scrolling
form with an offline regression test, and #1649 proposes a fixed
heading.

## Response draft

This is the same layout bug #2098 and #1649 describe, and #2098's
direction (heading participates in the scroll but stays legible, or a
fixed header - the two proposals need picking between) is the fix. If
#2098's test is offline-runnable it should be the acceptance test for
whichever approach lands. No strong opinion from here on fixed vs
scrolling - fixed headings read better across seven panes; scrolling
headings avoid the collapsed-window jump. A Mac contributor can take
either with the existing test.
