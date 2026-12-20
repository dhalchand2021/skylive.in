# Issue #863 — Windows 11: Background and Private modes return off_target_window

- Upstream: https://github.com/walidboulanouar/freefall/issues/863
- Status: **needs platform**

## Verdict

Windows client bug (Rust): Background and Private modes return
`off_target_window` for a normally-bound target (MSI install, OpenRouter
configured, other modes work). Target-binding/foreground logic in the
Windows client; needs cargo + Windows to reproduce.

## Response draft

`off_target_window` in Background/Private usually means the bound window's
handle went stale (or the bind used the wrong PID at start). A log line
with the bound PID/HWND at bind time and at the failing action would show
which side is wrong. Needs a Windows contributor with cargo to land the
fix - this environment can't run the client.
