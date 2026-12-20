# Issue #1297 — macOS, Private mode on System Settings: a sidebar click does nothing in Background (reported ok), is refused in Drive (no reason shown), and the task still ends "done"

- Upstream: https://github.com/walidboulanouar/freefall/issues/1297
- Status: **needs platform**

## Verdict

macOS Private-mode behaviour report with three distinct defects: a
sidebar click in Background reports ok while doing nothing, the same click
in Drive is refused with no reason shown, and the task still ends 'done'.
Needs the reporter's history.json lines plus a macOS build to reproduce;
the missing refusal reason in Drive is the most tractable (surface the
gate's reason in the client).

## Response draft

Three fixes hiding in one report: (1) Background ok-but-noop means the
action's acknowledgement isn't verifying the effect - same family as #214;
(2) Drive refusals must carry the gate's reason to the UI (the reason
exists on the brain side); (3) a task whose actions were all refused must
not end 'done' - it should end refused/failed. The history.json excerpt for
each would let a Mac contributor fix them independently.
