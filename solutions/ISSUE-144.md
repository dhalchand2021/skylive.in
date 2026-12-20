# Upstream #144: Run receipt: what was asked, what ran, before and after

https://github.com/walidboulanouar/freefall/issues/144 · Status: **feature request (help-wanted enhancement) — not implemented on current main**

---

**Verdict:** Not implemented as a user-facing "receipt" (History shows steps + note; no before/after bundle).

**Where a PR would start:** reuse `DiagnosticReport.Facts` structure (`AppState+Report.swift`) to render per-run: request text, step list with outcomes, final note, frame thumbnails opt-in; export from History.
