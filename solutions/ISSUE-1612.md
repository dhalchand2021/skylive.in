# Issue #1612 — macOS logs a switch to the on-device voice even when it skips fallback after a partial reply

- Upstream: https://github.com/walidboulanouar/freefall/issues/1612
- Status: **needs platform**

## Verdict

macOS client logs 'using the on-device voice' when a cloud reply cuts off
after the first audio block but the fallback never actually speaks the line -
an interrupted reply looks like a successful handoff. Client-side logging
state machine; the reporter has an offline repro on 4ddb9ab, but verifying a
fix needs macOS.

## Response draft

The log line should reflect what happened, not what was planned: if the
fallback is never asked to say the line, log 'reply cut before the fallback
spoke' instead of the handoff message. Your offline repro is the right
basis for a test - a Mac contributor can land the log-state fix with it.
