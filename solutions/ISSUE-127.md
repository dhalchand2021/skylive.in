# Upstream #127: Rank and trim the element list by the request

https://github.com/walidboulanouar/freefall/issues/127 · Status: **feature request (help-wanted enhancement) — not implemented on current main**

---

**Verdict:** Not implemented — `build_context` (`src/freefall/brain/prompt.py`) sends the whole element table; no budget/ranking.

**Where a PR would start:** pure-Python, the friendliest PR in this block: score rows by word overlap with the task text (role/label/value), keep focused + recently-acted rows, fixed byte budget, keep `#N` stable, log dropped count. Tests: `tests/test_replan_ax.py`/`test_elements.py` style fixtures. See also #65 (text-only ax work).
