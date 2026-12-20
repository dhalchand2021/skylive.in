# Upstream #125: Draw numbered marks on the frame so the model can pick a target by number

https://github.com/walidboulanouar/freefall/issues/125 · Status: **feature request (help-wanted enhancement) — not implemented on current main**

---

**Verdict:** Not implemented — frames are sent untouched; no `marks` option in `freefall.toml` (`src/freefall/config.py`).

**Where a PR would start:** drawing already exists client-side (`Draw.swift`/`draw.py` trails) — reuse the tag-drawing path on a *copy* of the frame before upload, config flag `marks = true`, prompt sentence in `brain/prompt.py`. Bench scenario in `src/freefall/bench_live.py`.
