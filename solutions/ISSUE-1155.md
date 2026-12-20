# Issue #1155 — Freefall v0.2.0 on Windows 11: no_target_app Error and Keyboard Input Not Working

- Upstream: https://github.com/walidboulanouar/freefall/issues/1155
- Status: **triage**

## Verdict

Windows 11 support report: `no_target_app` in Background mode + typing
doesn't work. The client's own contract explains the first half:
`clients/core/runner.rs` refuses Background mode without `--private APP`
('background mode acts on one app: add --private APP'), and the Start-menu
launcher runs dry-run by default. The report doesn't show the command line
used, so the fix is likely invocation, not code.

## Response draft

Background mode only acts on a bound app: run it as
`freefall-windows --mode background --private notepad --text "..."` (bind
the target by name). The Start-menu entry deliberately runs dry-run and
full-screen, so `no_target_app` there is expected. If it still fails with a
correct `--private`, send the exact command and the client's stderr - that
would be a real binding bug.
