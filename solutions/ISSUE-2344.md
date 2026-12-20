# Issue #2344 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2344
- Status: **needs a platform**

## Verdict

macOS speech issue: with Speak replies on, the on-device engine and the
Default voice, a reply in a language other than the Mac's is skipped - a
Chinese reply on an English Mac plays as silence, mixed replies play only
their Latin words. The fix is in the app's AVSpeechSynthesizer usage
(language detection or per-reply voice selection), Swift-side.

## Response draft

Needs the macOS client toolchain - the brain already sends the reply text verbatim; the app must pick a voice matching the text's language.
