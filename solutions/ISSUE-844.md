# Issue #844 — macOS: single-app capture stops updating after moving the window to another display

- Upstream: https://github.com/walidboulanouar/freefall/issues/844
- Status: **needs platform**

## Verdict

macOS bug: single-app capture stops updating after the window moves to
another display; reconnecting with the window on the second display still
shows the first display's stale frame. Capture-session/display coupling in
the Swift client; needs two displays + macOS to reproduce and verify a
fix.

## Response draft

Sounds like the capture stream stays bound to the original display's
surface. The usual fix is to rebuild the SCStream (or reattach the
window's new display) when the window's screen changes - an NSScreen /
didChangeScreen notification hook. Needs a Mac contributor with an external
display to verify.
