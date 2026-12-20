# Issue #748 — Windows: WinCapture caches monitor layout at startup, causing stale bounds and NoTargetWindow after display rearrangement

- Upstream: https://github.com/walidboulanouar/freefall/issues/748
- Status: **needs platform**

## Verdict

Windows client bug (Rust): `WinCapture::new` enumerates monitors once
(`clients/windows/src/win/capture.rs:225-237`) and caches the layout, so a
display rearrangement leaves stale bounds and the run ends with
`NoTargetWindow`. Re-enumerating on capture failure (or on WM_DISPLAYCHANGE)
fixes it; needs cargo + a multi-monitor Windows machine to verify, neither
of which exists in this environment.

## Response draft

Agreed: the monitor layout must be re-read when a capture comes back empty
(or on WM_DISPLAYCHANGE) instead of trusting the startup snapshot. Patch
outline is in the issue (re-enumerate in the failure path, keep the cache
for the happy path). Needs a Windows contributor with cargo to land and
verify it - this environment has no Rust toolchain.
