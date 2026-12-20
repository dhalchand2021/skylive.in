# Upstream #161: Speak `say` replies in the Windows and Linux clients

https://github.com/walidboulanouar/freefall/issues/161 · Status: **feature request (help-wanted enhancement) — not implemented on current main**

---

**Verdict:** Not implemented — Windows/Linux clients parse `say` lines (`clients/core/src/lines.rs`) but nothing speaks them (no TTS backend in `clients/windows|linux`).

**Where a PR would start:** behind a `speak = true` flag: Windows `ISpVoice`/`SAPI` via COM, Linux `speech-dispatcher`/`espeak-ng` subprocess; line already carries text so no protocol change; dry-run prints only.
