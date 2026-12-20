# Issue #793 — linux: a run whose first capture sent no frame exits 0 and says nothing

- Upstream: https://github.com/walidboulanouar/freefall/issues/793
- Status: **needs platform**

## Verdict

Linux client bug (Rust): a run whose first capture sends no frame exits 0
with nothing on stderr (`clients/core/src/runner.rs:193-196` at 027b9aa) -
the bare-run path treats 'no frame' as success. Should exit non-zero with a
clear message (matching the Windows client's behaviour). Rust, needs cargo
to build and test; unavailable in this environment.

## Response draft

Agreed - 'connected, no screen sent' must not read as success when a run
was asked to capture. Suggested fix: in the no-text path, distinguish
'connection check only' (exit 0, the current message) from 'capture failed'
(exit 1 with the capture error on stderr). Needs a Linux contributor with
cargo; the runner.rs change is small and testable with the existing
fakes.
