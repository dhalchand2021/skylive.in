# Upstream #141: Watch for something on screen and tell me (or act) when it happens

https://github.com/walidboulanouar/freefall/issues/141 · Status: **feature request (help-wanted enhancement) — not implemented on current main**

---

**Verdict:** Not implemented.

**Where a PR would start:** poll loop over the frame gate (`frame_guard` machinery) with a declarative predicate (region + template text), notify via `say`/OS notification, optional `act`; budget it against the daily spend cap (#152).
