# Upstream #139: Teach by showing: record your own clicks and keys and turn them into a routine

https://github.com/walidboulanouar/freefall/issues/139 · Status: **feature request (help-wanted enhancement) — not implemented on current main**

---

**Verdict:** Not implemented (no recording of user's own clicks/keys). Closest: Background-mode notes, not capture.

**Where a PR would start:** InputTap (`app/Sources/FreefallClient/InputTap.swift`) already observes raw input with the event tag filter — record untagged user events while a "record" toggle is on, emit `routine` steps on stop; reuses routines store.
