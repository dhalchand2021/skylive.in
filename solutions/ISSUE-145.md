# Upstream #145: Hands-free mode: talk without holding a key (opt-in)

https://github.com/walidboulanouar/freefall/issues/145 · Status: **feature request (help-wanted enhancement) — not implemented on current main**

---

**Verdict:** Not implemented (push-to-talk remains hold-to-talk; Live is the separate streaming mode).

**Where a PR would start:** `Voice` settings toggle → client keeps mic open after talk key, VAD closes the utterance (`audio/` already has VAD), auto-send with the same STT path; must respect voice-stays-local (`is_local(stt)`) refusal like Live does.
