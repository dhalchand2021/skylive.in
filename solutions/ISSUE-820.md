# Issue #820 — Linux GNOME Wayland: background mode never starts, the GlobalShortcuts portal says "An app id is required"

- Upstream: https://github.com/walidboulanouar/freefall/issues/820
- Status: **needs platform**

## Verdict

Linux/GNOME Wayland bug (Rust): background mode dies with 'needs a way to
stop the agent' before the shortcut dialog because
`start_shortcut_monitor(tx).ok()` swallows the portal error; the real cause
is `org.freedesktop.portal.Error.NotAllowed: An app id is required` - the
GlobalShortcuts portal call must pass the application ID. Fix in
`clients/linux/src/lib.rs`; needs cargo + a GNOME Wayland session to
verify.

## Response draft

The swallowed `.ok()` hid the real error: the GlobalShortcuts portal
needs an application ID and we weren't passing one. Fix is to pass the
freedesktop app ID (and stop discarding the error so the next failure is
visible too). Needs a Linux contributor with cargo on GNOME Wayland to land
and verify it.
