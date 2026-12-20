# Issue #1240 — Freefall v0.2.0 on Windows 11: Private Mode Fails to Detect Visible Notepad Window

- Upstream: https://github.com/walidboulanouar/freefall/issues/1240
- Status: **needs platform**

## Verdict

Windows bug: Private mode fails to detect a visible Notepad window
(MSI v0.2.0). Same family as #863/#1155 (target binding/foreground logic
in the Windows client). Needs cargo + Windows to reproduce; the exact
command line and client stderr would narrow it immediately.

## Response draft

Private mode binds by exact app name - please run with
`--private notepad` (lowercase) and paste the command plus stderr. If it
still reports no target with the window focused, that's the binding bug
family from #863 and we'd want the client's log lines around the bind.
Needs a Windows contributor with cargo to land a fix.
