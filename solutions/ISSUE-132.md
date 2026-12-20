# Upstream #132: Ask when unsure: point and ask instead of clicking at low confidence

https://github.com/walidboulanouar/freefall/issues/132 · Status: **feature request (help-wanted enhancement) — not implemented on current main**

---

**Verdict:** Not implemented — no low-confidence/point-and-ask path (resolver's `Chooser` decider exists for *finding* targets, not for declining).

**Where a PR would start:** `live/resolve.py` + `brain/loop.py`: when resolver confidence < threshold, emit a `point` ask (the ask/confirm plumbing already exists via `task asked` status) instead of pixel click.
