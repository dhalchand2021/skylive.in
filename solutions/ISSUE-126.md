# Upstream #126: See every display in one turn, with the pointer's display marked as the main one

https://github.com/walidboulanouar/freefall/issues/126 · Status: **feature request (help-wanted enhancement) — not implemented on current main**

---

**Verdict:** Not implemented — capture is single-display under the pointer (`src/freefall/capture/`, `displays_win.py` has enumeration only).

**Where a PR would start:** new `displays = all` config, one JPEG per display per turn (the ring already carries `meta`), protocol label + pointer-display flag, mapping note in `clients/protocol/`. Privacy disclosure text in `privacy.py` must name the display count.
