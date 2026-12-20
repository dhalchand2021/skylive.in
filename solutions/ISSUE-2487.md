# Issue #2487 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2487
- Status: **triage**

## Verdict

Windows 11, v0.3.0 MSI, Gemini with a valid key: `freefall-windows
--mode dry-run` succeeds, but launching from the Start Menu fails with
`bad_event: Invalid event or busy session`, even with `--fake` and no proxy.
The dry-run/connection check passing while the full launch fails points at
the session/bootstrap path after the connection check, not at the provider.

This shares its error string with #73 (the startup failure hidden as
"Invalid event or busy session"), and the Windows launch path still has no
maintainer-verified repro on this branch - the fixes here (#2399 and the
task-store work) were verified against Firefox/UIA errors, not this boot
failure. Needs a Windows machine running the MSI with a debug log
(`brain.log` around the failing launch) to see which event is rejected.

## Response draft

Triaged: the failure is in the Windows launch path after the connection
check succeeds, and it shares its hidden error string with #73. We need a
`brain.log` from one failing Start Menu launch on the MSI to see which event
is rejected - a debug log from the moment of `bad_event` is the next step.
