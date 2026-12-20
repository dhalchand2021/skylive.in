# Upstream #136: Keep long tasks inside the model's context window (compaction)

https://github.com/walidboulanouar/freefall/issues/136 · Status: **feature request (help-wanted enhancement) — not implemented on current main**

---

**Verdict:** Not implemented — `brain/loop.py` grows the transcript each turn with no compaction; `stream_guard` only protects the reply stream.

**Where a PR would start:** at a token budget, summarise older turns into a `context` note (existing note mechanism), keep last N turns + current frame verbatim; add `compaction` counters to `RunResult`; tests with a scripted provider asserting planner prompt size cap.
