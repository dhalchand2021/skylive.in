# Issue #1807 — Gemini Live drops the start of the user’s caption when the last chunk arrives

- Upstream: https://github.com/walidboulanouar/freefall/issues/1807
- Status: **triage**

## Verdict

Gemini Live caption bug: when the last chunk arrives, the start of the
user's caption is dropped (replayable offline with StubGeminiSession from
tests/test_live.py using Google's transcription fixtures). Buffering/
finalisation order in the caption handler.

## Response draft

The final chunk is finalising the caption from the wrong buffer window -
likely clearing or re-basing on the last chunk instead of concatenating
everything since the first. Your offline replay with the official
transcription fixtures is exactly the test to land; the fix should be
contained to the caption accumulator in live/gemini.py.
