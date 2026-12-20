# Issue #1774 — Talk shortcut goes back to ⌃Space after a relaunch when ⌃Space switches input sources

- Upstream: https://github.com/walidboulanouar/freefall/issues/1774
- Status: **needs platform**

## Verdict

macOS: the talk shortcut falls back to Ctrl+Space after a relaunch when
Ctrl+Space is the input-source switcher - readiness.json reports
`talk-shortcut` as a problem after Quit & Reopen (the Screen Recording
re-grant flow). Shortcut re-registration in the Swift app; needs macOS to
reproduce and verify.

## Response draft

The relaunch path is re-registering the shortcut before checking the
input-source conflict (or losing the previously chosen replacement).
readiness.json already names `talk-shortcut`, which is the right signal -
the fix is to re-apply the conflict-free choice at launch, not only at
first run. Needs a Mac contributor to verify with a Ctrl+Space
input-source machine.
