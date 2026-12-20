# Issue #1063 — Instant commands: match common Bangla and Roman Bangla phrases

- Upstream: https://github.com/walidboulanouar/freefall/issues/1063
- Status: **triage — claimed by a contributor, waiting for their PR**

## Verdict

A well-scoped duplicate of the language-extension pattern already landed for
Spanish and (on this branch) Simplified Chinese (#929): exact whole-utterance
phrases for scroll, click and the browser-only shortcuts, both scripts
(Bangla + Banglish), same safety rules, no new actions.

The reporter states "I'm taking this one — PR to follow with tests mirroring
the Spanish cases", per the roadmap's claim-first convention (#165), so the
right move upstream is to let that PR land rather than start a second
implementation. When reviewing it: exact-match only (the Chinese table on
this branch, `_chinese_instant` in `src/freefall/instant.py`, is the
template), browser-only phrases behind `is_browser()`, and near misses must
return None.

Related claims with the same status: #952 (Urdu/Roman Urdu, reporter has a
local implementation with 41 tests), #1004 (Hindi/Hinglish).
