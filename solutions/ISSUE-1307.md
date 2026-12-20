# Issue #1307 — macOS: single-app frame heartbeats stall on a quiet external display without moving the window

- Upstream: https://github.com/walidboulanouar/freefall/issues/1307
- Status: **needs platform**

## Verdict

macOS capture bug with a precise, model-free repro: single-app frame
heartbeats stall on a quiet external display when the window doesn't move
(1x, macOS 26.7.3, 9f629e4). Suggests the capture stream only refreshes on
damage/position change and the heartbeat path doesn't force a frame.
Needs macOS + that display setup to verify a fix.

## Response draft

A stall on a perfectly still window points at relying on display damage
instead of requesting frames on the heartbeat cadence (SCStream's
minimumFrameInterval / a periodic frame request). Your repro needs no model
or audio - ideal for a regression test on a Mac: N heartbeats, expect N
frames. Happy to review a patch that forces a frame per heartbeat.
