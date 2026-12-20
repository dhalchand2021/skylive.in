# Upstream #147: Dictation mode: a second shortcut that types what you say into the focused field

https://github.com/walidboulanouar/freefall/issues/147 · Status: **feature request (help-wanted enhancement) — not implemented on current main**

---

**Verdict:** Not implemented (no second dictation shortcut; `tasks/routines.py` match was a false positive).

**Where a PR would start:** client-local: on dictation key, run the normal STT pipeline but emit `insert_answer(text)` (exists, `server/session.py`) instead of a task; privacy disclosure unchanged.
