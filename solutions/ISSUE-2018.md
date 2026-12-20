# Issue #2018 — macOS Background mode stops before typing into YouTube search in Brave

- Upstream: https://github.com/walidboulanouar/freefall/issues/2018
- Status: **needs platform**

## Verdict

macOS + Brave/YouTube: Background task recorded 'Clicked' and 'Pressed
cmd+a' then stopped with 'command failed or denied' before any text
appeared, twice (once with a manually cleared field). The failure is in
the AX interaction with Brave's web content - the same class as the
secure-field/AX failures in #1217/#1855 - which needs macOS Accessibility
to reproduce and trace.

## Response draft

The pattern (two lines run, then a denial with no text) matches an AX
write that Brave refuses rather than a planner problem - the cleared-field
retry failing the same way points at the target element, not the stale
text. Could you capture the session log for one failing run (the `log:`
line's path, or runs/ folder)? The AX error the executor records at the
denial is what a Mac contributor needs to fix the element lookup or
switch the lane to the browser DevTools path (#135).
