# Issue #1217 — Every frame held with "can't check the focused field": system-wide AXFocusedApplication fails with -25204 while the front app answers

- Upstream: https://github.com/walidboulanouar/freefall/issues/1217
- Status: **needs platform**

## Verdict

macOS bug: whole-screen mode holds every frame with
'can't check the focused field for a password' because the system-wide
`kAXFocusedApplication` query fails with -25204 while the front app itself
answers - the password-protection check fails closed and blocks the run.
Fix in the Swift AX path (fall back to the front app's focused element when
the system-wide query errors). Needs macOS to verify.

## Response draft

Fail-closed is right for password fields, but a -25204 from the
system-wide query shouldn't count as 'a password field might be focused' -
it should fall back to querying the front app directly (which you showed
answers), and only hold the frame when *that* says secure. Needs a Mac
contributor to land it; your error code + fallback evidence is the PR
description.
