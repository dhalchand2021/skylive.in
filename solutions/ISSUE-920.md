# Issue #920 — Windows Installer Not Working

- Upstream: https://github.com/walidboulanouar/freefall/issues/920
- Status: **triage**

## Verdict

Support report: 'Nothing happens, just doesn't install' - no OS build, no
screenshot of an error, no event-log detail. Same family as #925; the MSI
needs Windows to diagnose.

## Response draft

Nothing-happens installs are usually SmartScreen or a per-machine MSI
policy. Try: download again, right-click the MSI > Properties > Unblock,
then install with `msiexec /i freefall.msi /l*v log.txt` and send the
`log.txt` if it still fails - that log names the exact failing action.
