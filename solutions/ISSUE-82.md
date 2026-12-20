# Solution — upstream #82: STT mis-detects the language on short French utterances, no way to force it

Upstream: https://github.com/walidboulanouar/freefall/issues/82 · Repo: `walidboulanouar/freefall` · Status tracked in [`SOLUTIONS.md`](../SOLUTIONS.md)

---

**Solution sweep — issue analysis against current `main`.**

**Status: fixed on current `main`.**

`stt_language` is now a first-class config field (`src/freefall/config.py`), exposed as `freefall serve --stt-language` and the app's Voice settings, and it flows into every transcription backend in `src/freefall/audio/stt.py`:

- `OpenAITranscription.__init__(..., language=...)` → `transcribe()` sends `data["language"] = self.language` to `/audio/transcriptions` (the exact gap this issue reported),
- `GeminiTranscription` puts the language in its prompt (`The speaker uses French. ...`),
- local/whisper paths pass it through as well.

`normalize_language()` accepts any ISO 639-1 code (`fr`, `es`, `pt-BR`, …) or `auto` and rejects anything else at startup, so «ouvre Chrome» stops being transcribed as English. Tests: `tests/test_early_stt.py`, `tests/test_local_speech.py` and the STT suite cover the forwarded parameter.
