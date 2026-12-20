# Issue #1797 — Windows Defender safety gate misses quoted service names, sc server targets, and service display names

- Upstream: https://github.com/walidboulanouar/freefall/issues/1797
- Status: **triage**

## Verdict

Safety-gate hardening: WINDOWS_ASK_TEXT misses quoted service names
(`sc stop "WinDefend"`), `sc` targets, and service display names, so some
Defender-stopping commands pass without asking. The same patterns are
mirrored in `clients/brain/gate/src/pypatterns.rs`, so a fix must land in
both files to keep the parity the gate tests assert.

## Response draft

Good find - the bypass shapes are all whitespace/quote variants of
patterns we already deny. The fix is mechanical but dual: add the
spellings to WINDOWS_ASK_TEXT in `safety/gate.py` AND the Rust mirror in
`pypatterns.rs`, then run the gate parity tests. We can't build Rust in
every environment, so please include the cargo test run in the PR
description - each new pattern wants a deny case and a benign allow case
(`sc query` must still pass).
