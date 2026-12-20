# Issue #1105 — Cannot able to run freefall brain in CMD

- Upstream: https://github.com/walidboulanouar/freefall/issues/1105
- Status: **triage**

## Verdict

Support report: typing `freefall-brain.cmd` in CMD gives 'not recognized'.
That file lives in the install folder (it is not on PATH by design - the
Start-menu entry launches it); the user-facing commands are `freefall` /
the Start menu entry.

## Response draft

`freefall-brain.cmd` isn't a PATH command - it ships inside the install
folder and the Start menu entry calls it for you. To run things by hand:
open the Freefall install folder in CMD and run `freefall-brain.cmd` there,
or use the Start menu entry which starts the brain and asks for a task.
