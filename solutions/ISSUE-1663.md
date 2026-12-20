# Issue #1663 — macOS: Page Up reported twice but scoped Chrome README did not move

- Upstream: https://github.com/walidboulanouar/freefall/issues/1663
- Status: **needs platform**

## Verdict

macOS Drive: Page Up reported twice but a Chrome README didn't scroll -
key reporting vs effect mismatch in scoped Chrome. Needs history.json and
a Mac to reproduce (Chrome sometimes swallows synthetic Page Up without
focus in the content area).

## Response draft

Two 'reported' Page Ups with no scroll usually means the keystrokes landed
outside the content area (Chrome's omnibox focus) or were swallowed as
unhandled. A history.json excerpt plus whether clicking the page body first
changes the result would separate client key-posting from Chrome focus -
then the fix is either focus handling or the scroll verification.
