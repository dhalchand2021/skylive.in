# Issue #952 — Instant commands: match common Urdu and Roman Urdu phrases (scroll, browser shortcuts, click)

- Upstream: https://github.com/walidboulanouar/freefall/issues/952
- Status: **triage**

## Verdict

Feature request: instant-command phrases for Urdu/Roman Urdu (scroll,
browser shortcuts, click), parallel to Spanish (#1000-era tables) and
Chinese (#929). The instant parser supports the pattern; the work is
curating correct phrases with a native speaker and adding table tests -
claimed/coordination, not a defect.

## Response draft

Same shape as #929: a phrase table + tests in `src/freefall/instant.py`.
The risk is wrong or ambiguous translations, so this needs a native Urdu
speaker to own the table. If you'd like to take it, open a PR with the
phrases plus tests in the #929 style and we'll review.
