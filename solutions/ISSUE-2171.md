# ISSUE-2171: Only the first word of a voice prompt reaches the brain in Live mode on macOS

- **Upstream:** https://github.com/walidboulanouar/freefall/issues/2171
- **Status:** needs-platform
- **Dates:** reported 2026-12-17 (v0.3.0)

## Summary

In Live (continuous voice) mode on macOS, only the first word of a spoken
prompt is delivered; the brain never receives the rest of the sentence.

## Findings

Live mode's transcript pipeline is platform-adjacent (the macOS speech
feed feeds `voice/`'s continuous path), while push-to-talk uses the same
recognizer with different buffering. A first-word-only symptom points at
the stream being cut at the first endpointing event — the recognizer
finalizes on a pause and the session is not kept open for the remainder.

## Status: needs-platform

No macOS audio stack here (no speech framework, no mic) — the cut point
cannot be observed.

## Next

On the Mac: `log --jsonl` while speaking a full sentence in Live mode —
does the recognizer emit one partial then finalize, or do subsequent
partials never arrive? The answer picks between "endpointing closes the
stream" (keep-alive after first final) and "the client stops feeding"
(buffering bug in the macOS audio tap).
