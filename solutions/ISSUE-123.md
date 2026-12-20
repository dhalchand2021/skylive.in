# Upstream #123: Read text on screen when an app has poor accessibility (on-device text recognition)

https://github.com/walidboulanouar/freefall/issues/123 · Status: **feature request (help-wanted enhancement) — not implemented on current main**

---

**Verdict:** Not implemented (no Vision/OCR hook in `app/Sources` for element tables). Current main still falls back to pixels when `ax.elements` is empty.

**Where a PR would start:** `app/Sources/FreefallClient/` — run `VNRecognizeTextRequest` on the frame when the element table for the target app is empty, merge rows as `#N` entries marked `source: text`, cap + merge into lines exactly as the issue proposes. Tests: FixtureApp with a canvas-only view.
