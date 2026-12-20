# Issue #1731 — macOS: speech fallback can send a recording that was rejected as busy

- Upstream: https://github.com/walidboulanouar/freefall/issues/1731
- Status: **triage**

## Verdict

macOS speech race: a second push-to-talk gets 'Still transcribing, try
again' yet its recording can still be sent later when the first
transcription fails and asks for on-device fallback - a rejected-as-busy
recording should never reach the planner. Cross-cutting (client audio queue
+ brain audio_busy state); needs the reporter's offline harness to test a
generation/epoch guard.

## Response draft

The invariant should be: a recording rejected with audio_busy is dropped
immediately (its slot freed), and only the recording that owns the active
transcription request may be handed on - an epoch counter on the talk
session would enforce it. Your step-by-step repro is the regression test;
happy to review a patch that drops rejected recordings at the point of
rejection.
