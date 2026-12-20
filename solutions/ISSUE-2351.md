# Issue #2351 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2351
- Status: **needs a platform**

## Verdict

macOS capture bug: after lock/unlock the frame stays on the lock-screen
picture, observe reuses one sequence number, and acting fails with
"waiting for a fresh frame"; only restarting the app recovers
(stream(_:didStopWithError:) only logs).

## Response draft

Needs the macOS client toolchain - the screen stream must restart (or error out to the brain) when the capture session stops after unlock; Swift-side.
