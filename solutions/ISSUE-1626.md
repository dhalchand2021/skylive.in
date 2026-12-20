# Issue #1626 — Windows MSI: bundled Python 3.13.17 is the last 3.13 build python.org ships for Windows

- Upstream: https://github.com/walidboulanouar/freefall/issues/1626
- Status: **triage**

## Verdict

Informational: the MSI's pinned CPython 3.13.17 embeddable zip is the last
Windows build python.org publishes for 3.13 (later 3.13 releases are
source-only), verified by the reporter with HTTP 200 on the pinned URL and
build-msi.ps1 already SHA-256-pinning it. No defect - a supply-chain note
for the packaging docs.

## Response draft

Correct and already reflected in build-msi.ps1 (the zip is SHA-256
pinned). Worth a line in the packaging README: '3.13.17 is the last
Windows embeddable for 3.13; the next bump is 3.14'. Thanks for verifying
the URL still serves.
