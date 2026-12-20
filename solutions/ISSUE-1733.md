# Issue #1733 — Windows and Wayland: a frame queued before a click can count as a change after it

- Upstream: https://github.com/walidboulanouar/freefall/issues/1733
- Status: **needs platform**

## Verdict

Windows/Wayland: a frame queued BEFORE a click can count as evidence the
click worked - `Client::capture_once` marks `captured` just before `grab()`
while WGC/PipeWire pixels may already sit in the buffer. The reporter
reproduced it offline with the Rust client's in-memory transport. Fix:
timestamp/frame-epoch the capture relative to the action. Rust; needs
cargo.

## Response draft

The in-memory repro nails it: the change detector must compare
post-action frames only - stamp each grabbed frame with a sequence number
and ignore frames whose grab started before the action was posted. Same
shape as the #1307 heartbeat issue. A Rust contributor with cargo can land
the epoch guard with your in-memory test.
