# Upstream #140: Run a saved routine on a schedule

https://github.com/walidboulanouar/freefall/issues/140 · Status: **feature request (help-wanted enhancement) — not implemented on current main**

---

**Verdict:** Not implemented — no scheduler (only `point/wire.py` match on "schedule" words).

**Where a PR would start:** brain-side `freefall schedule add "<routine>" at <cron>` persisted next to routines (`tasks/`), a single loop thread firing `run` events through the normal gate (confirmations still apply when the app is unlocked).
