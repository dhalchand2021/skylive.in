# Issue #1190 — windows version is not even opening

- Upstream: https://github.com/walidboulanouar/freefall/issues/1190
- Status: **triage**

## Verdict

Support report: MSI installs but the app kills itself right after launch,
nothing opens. No log, Windows build or event-viewer detail; the crash
could be the bundled brain, the client or a policy block (see #810 for the
unsigned-pyd family).

## Response draft

A launch crash needs one of: the Windows Event Viewer entry for
freefall-windows.exe (Application log), or a manual run
(`C:\Program Files\Freefall\bin\freefall-windows.exe --fake`) pasted from a
terminal. Also worth checking whether an endpoint-protection policy blocks
unsigned binaries (the #810 family). With either artifact we can take it
from there.
