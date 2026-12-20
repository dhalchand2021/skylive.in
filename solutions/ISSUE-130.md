# Upstream #130: Run app menu commands by path: menu "File > Export…"

https://github.com/walidboulanouar/freefall/issues/130 · Status: **feature request (help-wanted enhancement) — not implemented on current main**

---

**Verdict:** Not implemented — no `menu` command in the grammar (`src/freefall/commands.py`).

**Where a PR would start:** AX path walk (`AXMenuBar` → `AXPress`) in the macOS client behind the same gate; new line `menu "File > Export…"` with `menu_not_found`/`menu_disabled` errors; `inspect menu` listing for the prompt. FixtureApp has a real menu for tests.
