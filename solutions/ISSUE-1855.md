# Issue #1855 — macOS 14: main-thread deadlock in SecureFieldMask, unstoppable stale task, answer card replays

- Upstream: https://github.com/walidboulanouar/freefall/issues/1855
- Status: **needs platform**

## Verdict

Three bugs from a physical Intel Mac (macOS 14.5), all in shared code:
(1) a main-thread beachball where the secure-field AX scan
(`SecureFieldMask.scanSecure`) walks Freefall's own popover off the main
thread and deadlocks against AttributeGraph - the reporter's fix
suggestion is to skip our own pid; (2) a task from a killed session stays
`active` in history.json forever and Stop does nothing (brain-side
settlement of a quit session is partially covered by #1931/#1862 on this
branch, the app-side Stop path is Swift); (3) further findings in the PR
comment. Needs macOS to reproduce and verify.

## Response draft

Bug 1's own-pid skip in `scanSecure`/`probeFocused` looks right: the
prober must never AX-walk Freefall's own windows (that is also the shape
of #1217). Bug 2: the brain now settles tasks and removes its control
socket on SIGTERM (#1931), but the app-side `AppState.stop()` still needs
to settle history records from a dead session - the #1862 direction.
Both need a Mac contributor; your `sample` output is the regression
starting point.
