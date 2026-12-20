# Issue #1812 — macOS push to talk: ignore an on-device transcript that finishes after Stop

- Upstream: https://github.com/walidboulanouar/freefall/issues/1812
- Status: **triage**

## Verdict

Claimed-by-reporter: ignore an on-device transcript that finishes after
Stop (cancellation half split out of PR #1788). The PR owns the
which-recording-error case; this covers post-Stop completions. Coordination
- the reporter is writing the patch.

## Response draft

Sounds right, and the split from #1788 keeps both PRs reviewable: drop
any on-device result whose request id is no longer the active talk session
(an epoch counter, same shape as the audio_busy guard). Go ahead - a test
that Stops mid-transcription and asserts the late result never reaches the
planner would cover it.
