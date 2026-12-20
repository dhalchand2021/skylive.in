# Upstream #160: Tutor walkthrough: show one step, wait until I do it, then show the next

https://github.com/walidboulanouar/freefall/issues/160 · Status: **feature request (help-wanted enhancement) — not implemented on current main**

---

**Verdict:** Related but distinct: **Guide mode** exists (point/draw/explain, never acts — `tests/test_guide.py`, `GUIDE_VERBS`), which covers "show one step" but does not wait for the user's own action between steps.

**Where a PR would start:** Guide loop + a `wait for <predicate>` step (reuse the frame gate), advancing when the user's action matches the drawn step.
