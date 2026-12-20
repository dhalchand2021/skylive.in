# Upstream #146: Custom words for speech-to-text (names, products, jargon)

https://github.com/walidboulanouar/freefall/issues/146 · Status: **feature request (help-wanted enhancement) — not implemented on current main**

---

**Verdict:** Not implemented (no vocabulary/boostwords plumbing in `src/freefall/audio/`).

**Where a PR would start:** config `stt_words = []` → whisper `prompt`/initial_prompt for OpenAI STT, `hotwords` for local models (`local_speech.py` already sends options dict), UI chip in Voice settings.
