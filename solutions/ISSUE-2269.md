# Issue #2269 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2269
- Status: **already fixed on main**

## Verdict

Already fixed before this sweep landed: 247d68c "fix: a Linux brain reads
as Linux, not macOS (#1594)" changed platforms.local_platform() to return
the real host OS. Verified live on this branch:

- SafetyGate(LocalDecider(), mode="off").platform on Linux prints linux;
- press ctrl+w, press ctrl+q and press cmd+w all return the Windows
  confirm verdict instead of being allowed as macOS shortcuts.

The issue was filed against the stale base 67d3757, which predates #1594.

## Response draft

Already fixed on main (#1594) - no action needed; the reporter can update or close.
