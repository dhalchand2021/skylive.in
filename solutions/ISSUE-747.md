# Issue #747 — Windows: Background mode UIA actions steal foreground focus while takeover is disabled

- Upstream: https://github.com/walidboulanouar/freefall/issues/747
- Status: **needs platform**

## Verdict

Windows client bug (Rust): `clients/core/src/session.rs:592-595` disables
user takeover in Background mode on the assumption that background actions
never steal focus, but UIA `Invoke`/`SetValue` on real Windows 11 does move
foreground to the target. The fix (e.g. `UIA_SetFocusProperty` avoidance or
restoring the previous foreground window) belongs in the Windows/Rust
client, which cannot be built or run in this environment (no cargo, no
Windows).

## Response draft

Good catch - Background mode's 'never takes over' promise breaks when UIA
itself focuses the target. Suggested direction: capture the foreground HWND
before each action and restore it after, or use the no-focus invoke patterns
where available. We can't build or run the Windows client here, so this
needs a contributor with cargo + a real desktop to land the patch and the
session.rs test.
