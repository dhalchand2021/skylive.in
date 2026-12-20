# Issue #1783 — Windows v0.3.0: GraphicsCaptureSession.IsSupported fails with 0x80070005 (Access Denied)

- Upstream: https://github.com/walidboulanouar/freefall/issues/1783
- Status: **needs platform**

## Verdict

Windows: GraphicsCaptureSession.IsSupported fails with 0x80070005
(Access Denied) on Intel Iris Xe (v0.3.0). WGC permission/device issues
are hardware/driver/OS specific; the Rust client needs a fallback path
(mss/desktop duplication) or a clearer refusal. Needs cargo + that
machine.

## Response draft

0x80070005 from WGC on Iris Xe usually means the capture consent or a
driver-level denial - worth checking Settings > Privacy > Screen
recording for the exe, and whether other WGC apps (Snipping Tool) work on
that machine. Either way the client should fall back to a Desktop
Duplication capture instead of exiting; a Windows contributor with cargo
can land that, and your error code is the test case.
