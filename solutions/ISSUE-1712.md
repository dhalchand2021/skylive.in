# Issue #1712 — main issue

- Upstream: https://github.com/walidboulanouar/freefall/issues/1712
- Status: **triage**

## Verdict

Support report: after installing on Windows the UI doesn't run and
'it goes to powershell' - no screenshot, command or error text.

## Response draft

The Start menu entry should open Freefall directly (no PowerShell). If a
PowerShell window appears instead, that's the brain window's console host -
what does it print? A screenshot of the window plus
`C:\Program Files\Freefall\bin\freefall-windows.exe --fake` output from a
terminal would pinpoint it.
