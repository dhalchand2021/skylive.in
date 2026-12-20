# Issue #2513 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2513
- Status: **fixed on this fork**

## Verdict

`LiveAgent._audio` forwarded every mic chunk to `backend.send_audio`,
including silence - a silent stream keeps the provider-side VAD in its
closed state, so no `activity` event ever fires while the session happily
consumes silence.

Fixed in src/freefall/live/agent.py with `_AudioGate`: chunks feed the
existing `EnergyVAD(rate=24_000)`; before speech the gate forwards nothing
(only a 250 ms pre-roll buffer is kept), on speech start it flushes the
pre-roll and forwards speech, and on the VAD's hangover it closes the
utterance with `send_audio_end()` instead of forwarding the silent chunk.
`send_audio_end` is looked up on the backend: live/gemini.py now delegates
to the Gemini session's `send_audio_end`, while the OpenAI Realtime stream
is push-only and simply has no end marker (documented in `_audio_end`).
Shutdown (`pcm is None`) closes an open utterance. Metrics and
`last_voice_t` bookkeeping are untouched.

Tests in tests/test_live_audio_gate.py: a second of silence never calls
`send_audio`, speech after it does (pre-roll plus speech), the hangover
ends the utterance exactly once and silence stays out afterwards, and
`close()` ends an open utterance.

## Response draft

Fixed as proposed: `_audio` now gates the mic through the existing
EnergyVAD - silence never reaches the provider, speech gets a 250 ms
pre-roll, and the hangover calls `send_audio_end` (delegated on Gemini;
OpenAI Realtime is push-only and needs no end). Silent-buffer and
hangover tests live in test_live_audio_gate.py.
