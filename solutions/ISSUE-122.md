# Upstream #122: Ask about a part of the screen: select an area, mark it up, then ask

https://github.com/walidboulanouar/freefall/issues/122 · Status: **feature request (help-wanted enhancement) — not implemented on current main**

---

**Verdict:** Large macOS feature (selection overlay + markup toolbar + crop pipeline in `app/`). Not present on current main: no crop/selection path in `src/freefall/capture/`.

**Where a PR would start:** client-side full-screen NSPanel overlay capturing a drag rectangle, then a new `ask_crop` session event carrying JPEG + `crop` rect metadata; brain side already scopes context via `frame.meta`, so the prompt needs no protocol change beyond labelling the crop.
