# Issue #1876 — Intel-compatible build for mac

- Upstream: https://github.com/walidboulanouar/freefall/issues/1876
- Status: **needs platform**

## Verdict

Intel iMac 2020 on Sequoia shows the 'unsupported application' symbol
for the DMG: the release build is Apple-silicon-only (the Intel DMG
experiment is #1233). Building from source on Intel works with Xcode;
release packaging is the gap.

## Response draft

Correct diagnosis: v0.3.0 ships arm64 only, so Gatekeeper shows the
unsupported-app icon on Intel. Two paths: build from source on your Mac
(`make` with Xcode 16+, the #1233 thread has the notes), or the release
process moves to a universal2 DMG - that is a packaging decision for the
maintainer and would also close the Intel gap for everyone. If you build
from source, please report how it runs; a known-good Intel build note
would help the universal2 work.
