# Issue #2285 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2285
- Status: **needs a platform**

## Verdict

macOS crash: SIGSEGV in the CoreAudio IO thread inside MicStreamer.stop()
when the talk key is released, second push-to-talk of the session
(EXC_BAD_ACCESS, null jump address). The reporter's crash log points at the
Swift capture layer.

## Response draft

Needs the macOS client toolchain and a CoreAudio-capable machine - the crash is in MicStreamer.stop() (app Swift), not the Python brain.
