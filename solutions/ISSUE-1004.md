# Issue #1004 — Instant commands: match common Hindi and Hinglish phrases (scroll, browser shortcuts, click)

- Upstream: https://github.com/walidboulanouar/freefall/issues/1004
- Status: **triage**

## Verdict

Feature request: instant-command phrases for Hindi/Hinglish, parallel to
Spanish/Chinese (#929) and Urdu (#952). Same shape: phrase table + tests in
`src/freefall/instant.py`, needs a native/Hinglish speaker to own the
phrases - claimed/coordination, not a defect.

## Response draft

Same structure as #929/#952: add the Hindi/Hinglish table to
`src/freefall/instant.py` with tests. The curation needs a native speaker -
if you'd like to own it, a PR in the #929 style (phrases + parser tests) is
the right vehicle.
