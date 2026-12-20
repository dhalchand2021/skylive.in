# Issue #1266 — Windows 11 launch exits with “Windows.Graphics.Capture is not supported here

- Upstream: https://github.com/walidboulanouar/freefall/issues/1266
- Status: **needs platform**

## Verdict

Windows: client exits immediately with 'Windows.Graphics.Capture is not
supported here' (build 26200, checksum-verified MSI). Either the GPU/VM
doesn't support WGC or the feature probe fails; the client has no fallback
capture path on that machine. Needs cargo + that hardware to fix (e.g.
mss/desktop-duplication fallback, which the Python side already uses).

## Response draft

WGC can be unavailable on some GPUs/VMs, and right now the client treats
that as fatal. A fallback (Desktop Duplication via DXGI, or pointing users
at the Python CLI's `mss` backend) would turn this into a degraded run
instead of exit 1. Please also confirm the machine isn't a VM/remote
session - that changes which fallback is viable. Needs a Windows
contributor with cargo.
