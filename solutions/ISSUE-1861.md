# Issue #1861 — Windows: add microphone input for voice conversations

- Upstream: https://github.com/walidboulanouar/freefall/issues/1861
- Status: **triage**

## Verdict

Feature request: push-to-talk microphone input for the Windows client
(with local/processed disclosure and indicators), mirroring the macOS
voice story. The Windows client is text-only today; the brain already
supports voice (`--voice`), so this is client-side capture + STT routing
plus disclosure UI.

## Response draft

Agreed it belongs on Windows, and the split you draw (speaking TO
Freefall vs `say` speaking replies) is exactly the product line. The
brain side already takes `--voice`/`--stt`, so the work is: a push-to-talk
key + mic capture in `clients/windows`, the transcription request to the
configured STT, and a disclosure line saying where audio goes (local
parakeet vs hosted). A Windows contributor could land the capture half
first, with the existing voice tests as the pattern.
