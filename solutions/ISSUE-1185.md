# Issue #1185 — Linux (Wayland): ScreenCast links by the portal's node id in a fresh PipeWire connection; with a webcam attached the stream links to the camera and the client reports "no frame from the compositor yet"

- Upstream: https://github.com/walidboulanouar/freefall/issues/1185
- Status: **needs platform**

## Verdict

Linux/Wayland capture bug (Rust): the ScreenCast stream links by the
portal's node id in a fresh PipeWire connection, and with a webcam attached
the link lands on the camera node instead of mutter's screen stream - format
lists don't intersect, hence 'no frame from the compositor yet'. Root cause
is precisely identified in the PipeWire log. Fix belongs in the Linux
client's pipewire feature; needs cargo + that desktop to verify.

## Response draft

Excellent diagnosis - linking by node id without pinning the screen
node races the camera when both appear in one registry scan. The fix is to
resolve the node from the portal's stream identifier (the fd the portal
hands back) rather than re-enumerating, or to match the node's media class
before linking. Needs a Linux contributor with cargo; the log you captured
is exactly the regression evidence the PR should include.
