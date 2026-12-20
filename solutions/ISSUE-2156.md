# ISSUE-2156: huggingface.co connectivity breaks chatgpt: (parakeet) — every request raises

- **Upstream:** https://github.com/walidboulanouar/freefall/issues/2156
- **Status:** triage
- **Dates:** reported 2026-12-16 (v0.3.0)

## Summary

The fourth report of huggingface.co being unreachable from a network —
every `chatgpt: (parakeet)` request now raises, because Freefall reads
the pin's health from huggingface.co before dispatch.

## Findings

- The parakeet pin's URL was already re-pinned in this branch (`bc5a5dc`,
  #1720) to the snapshot that `make pins` last verified.
- huggingface.co still fails here too (curl exit 35, HTTP 000 — TLS-level,
  not 404), so the pin cannot be re-checked or re-pinned from this
  environment either.
- The canary (`make pins-canary`, #1758) is the tripwire that reports this
  class of breakage — it is what surfaced the earlier failures.

## Status: triage

Nothing to change in the repo until the host answers: the pin URL is
already the last-known-good snapshot, and re-pinning without a reachable
host would be guesswork.

## Next

When huggingface.co answers again (or from a network where it does):
`make pins` → re-pin if the snapshot moved → the canary should go green.
If the host stays dark for long, the catalog could fall back to a cached
pin copy — a design decision, not a hotfix.
