# Upstream #133: "Undo that": take back the last thing Freefall typed or changed

https://github.com/walidboulanouar/freefall/issues/133 · Status: **feature request (help-wanted enhancement) — not implemented on current main**

---

**Verdict:** Partial at best: the instant grammar has browser `undo` (`press cmd+z`), but there is no cross-cutting "undo the last thing Freefall typed/changed" action.

**Where a PR would start:** brain keeps the last executed line + its inverse (type → select+delete, click → nothing); `undo` instant verb and `say` fallback; run log already stores step records (`tasks/`).
