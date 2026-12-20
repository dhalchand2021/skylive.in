# Issue #1213 — Windows v0.2.0: Cannot connect to the Brain – connection refused on port 8765

- Upstream: https://github.com/walidboulanouar/freefall/issues/1213
- Status: **triage**

## Verdict

Support report: MSI installed, then running bin\freefall-windows.exe
directly gives connection refused on 8765. Expected: the brain isn't
started by the bare client - the Start-menu entry (freefall.cmd) starts the
brain first; a bare client with no brain answers exit 1 by design.

## Response draft

The client alone never starts the brain - port 8765 has nothing listening
until you use the Start menu entry (or run freefall-brain.cmd yourself in
the install folder). Start Freefall from the Start menu; if it still
refuses, open the 'Freefall brain' window on the taskbar and send what it
prints.
