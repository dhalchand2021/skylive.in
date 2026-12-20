# Issue #2047 — Speak replies is silent for Guide responses although voice test works

- Upstream: https://github.com/walidboulanouar/freefall/issues/2047
- Status: **needs platform**

## Verdict

Speak replies: Guide answers show as text but are not spoken with the
on-Mac engine selected; the built-in voice test is audible (Default and
Lekha). Whisper transcription works, so the audio path is partly alive.
No diagnostic log attached - needs the session log / voice worker log to
place the failure (synthesis vs playback vs the Guide-only gate).

## Response draft

The built-in test speaking while Guide replies do not narrows it to the
reply path, not the device: either the Guide answer never reaches the
voice worker (a gate that only speaks Drive/Background replies?) or the
on-Mac engine fails silently on this text while the test uses a different
engine. The voice worker's log (and whether Drive-mode replies speak with
the same engine) would pin it - if Drive replies DO speak, point us at
that difference and it becomes a small gate fix.
