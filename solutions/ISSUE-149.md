# Upstream #149: Spoken replies start with the first sentence, and talking cuts them off

https://github.com/walidboulanouar/freefall/issues/149 · Status: **feature request (help-wanted enhancement) — not implemented on current main**

---

**Verdict:** Not implemented — speak-replies buffer whole replies today (known issue: #2047 for Guide silence).

**Where a PR would start:** stream sentences to TTS as they complete (`say` handling in `live`/`guide`), duck/stop current speech when new voice arrives (`mic` threshold), macOS `AVSpeechSynthesizer` stop APIs in the client.
