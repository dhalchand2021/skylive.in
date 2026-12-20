# ISSUE-2164: Windows: new architecture and UIA-based sidecar for input injection

- **Upstream:** https://github.com/walidboulanouar/freefall/issues/2164
- **Status:** community
- **Dates:** posted 2026-12-16 (v0.3.0)

## Summary

An offer of a Windows-specific UIA (UI Automation) sidecar for input
injection — a redesign of how Windows actions reach applications.

## Assessment

The Windows path in-tree today is `input/win.py` (SendInput-family, with
the `#282` trust work on executables and files). A UIA sidecar would be a
parallel injection stack: new trust questions (the sidecar must be as
trusted as the injector it replaces — it is *the* privileged surface) and
a second implementation of every verb to keep in parity.

## Status: community

The contributor was asked to carry this through the repo's own process:
open a design issue with the trust model spelled out, then a PR per the
README's review rules (every change reviewed, `make ci` green, ported
with tests). Coordination is with the maintainer, not this branch.

## For the author

`CONTRIBUTING.md` — "How we review contributions" — is the contract;
lead with what the sidecar does that SendInput cannot, and how a user
verifies the sidecar binary is the one we shipped.
