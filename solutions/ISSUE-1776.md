# Issue #1776 — install.sh verifies a checksum fetched from the same release, then strips Gatekeeper quarantine

- Upstream: https://github.com/walidboulanouar/freefall/issues/1776
- Status: **triage**

## Verdict

Security-design observation: install.sh downloads the SHA256SUMS file
from the same release as the DMG, then strips the Gatekeeper quarantine -
so the checksum protects against transfer corruption, not a compromised
release; only signing/notarization raises the trust floor. Accurate
reading of the current script (scripts/install.sh on this branch).

## Response draft

You've described the trust model exactly: same-origin checksums catch
corruption, not compromise - the real fix is the signed+notarized
downloads on the roadmap (which also remove the quarantine step). Worth
stating this explicitly in the install docs so nobody over-reads the
checksum. Until then, the DMG's signature (when present) is the stronger
check to recommend.
