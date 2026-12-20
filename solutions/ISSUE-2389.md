# Issue #2389 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2389
- Status: **triage**

## Verdict

Feature request with a working prototype behind it: run Live mode on
text/vision-only providers by keeping turn-taking and voice on-device -
local VAD and speech-to-text, transcript plus the newest frame to the
model, tool calls through the existing LiveAgent, optional `say` for the
reply - so microphone audio never leaves the Mac.

The reporter validated every piece on macOS 27 (EnergyVAD, a loopback
Parakeet STT server, a Responses model with base64 frames and tool
round-trips, WAV back to PCM out) and named the in-tree blockers precisely:

- `voice_stays_local` (audio/stt.py:412) gates `live.start` on the STT
  vendor, not on whether the chosen Live backend would transmit mic audio;
- `make_backend` (live/__init__.py:46) only knows realtime-audio vendors;
- `speak` reaches `make_backend` only for `openai-realtime`
  (server/session.py), so a generic local-TTS backend never gets it;
- custom Live backends require editing the app bundle, which breaks the
  ad-hoc signature and revokes the TCC grants.

Those are design decisions, not bug fixes: which providers a built-in
"local compose" backend covers, how a capability flag replaces the vendor
check, and how backends get registered without touching the bundle. Filed
as an RFC for the maintainer; the reporter is willing to test.

## Response draft

Well-validated feature request: the pieces check out and the four blockers you named are all real (voice_stays_local keys off the STT vendor, make_backend only knows realtime vendors, speak only reaches openai-realtime, custom backends break the bundle signature). This needs a design decision on a "local compose" backend with capability flags rather than a patch - opening it as an RFC; your prototype is exactly the reference implementation we would want to test against.
