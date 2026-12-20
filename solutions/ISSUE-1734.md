# Issue #1734 — Gemini Live skips the fallback model when the model name starts with models/

- Upstream: https://github.com/walidboulanouar/freefall/issues/1734
- Status: **fixed on this branch**

## Verdict

Reproduced with the reporter's snippet: `live.fallbacks()` looked up the
original model string while the backends strip a `models/` prefix, so
`gemini-live:models/gemini-live-1` had no fallback while the bare spelling
did.

Fixed on this branch (commit `17ea1fa`): `fallbacks()` in
`src/live/__init__.py` -> `src/freefall/live/__init__.py` strips the
`models/` prefix before the lookup, and
`tests/test_live_duplex.py::test_fallbacks_stay_with_the_same_company`
pins both spellings to the same fallback tuple.

## Response draft

Fixed: the fallback lookup now strips the same `models/` prefix the
backends do, so both spellings fall back to gemini-4-live exactly as the
release notes describe. Your offline repro is in the test now - thanks for
pinning the exact asymmetry.
