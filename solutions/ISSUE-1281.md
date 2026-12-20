# Issue #1281 — Add Roman Urdu and Urdu Hindi code switching voice command fixtures

- Upstream: https://github.com/walidboulanouar/freefall/issues/1281
- Status: **triage**

## Verdict

Feature request: fixtures-first, cross-script (Roman Urdu/Urdu/Hindi,
code-switched) voice-command test set, complementary to the instant-command
tables in #952/#1004. Test-infrastructure work that needs native speakers
to author the fixtures; coordination, not a defect.

## Response draft

Agreed the fixtures should come first - a shared cross-script set would
pin expectations for both #952 and #1004 and for STT language detection.
Format suggestion: JSON lines of {audio/text, stt_language, expected
instant command or planner hand-off}, seeded into tests/ so both phrase
tables must pass the same set. Native speakers own the content; a PR with
the first ten cases would establish the pattern.
