# Issue #1598 — Custom voice and transcription engines: plug in the app you already use, plus a "give this to your agent" button

- Upstream: https://github.com/walidboulanouar/freefall/issues/1598
- Status: **triage**

## Verdict

Feature request: use the user's existing speech apps (FluidVoice
listening, Caramel-2 speaking) as engines, plus a 'give this to your agent'
hand-off button. Integration surface design (how an external engine joins
push-to-talk, its latency, its privacy story) - roadmap.

## Response draft

The 'bring your own engine' direction fits the local-first story, but it
needs a contract: an external engine must present itself as an STT/TTS
endpoint Freefall can call (the openai-compatible STT path already half
fits), with its own latency budget. Suggest scoping 'BYO engine = any
OpenAI-compatible speech endpoint + a Settings picker' first; the hand-off
button can ride the same settings.
