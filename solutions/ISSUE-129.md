# Upstream #129: Copy what is on screen as a table, list or JSON

https://github.com/walidboulanouar/freefall/issues/129 · Status: **feature request (help-wanted enhancement) — not implemented on current main**

---

**Verdict:** Not implemented — answer kinds are `say`/`click`… only (`src/freefall/commands.py` grammar); no csv/json answer line.

**Where a PR would start:** new `rows csv|json|md` line kind parsed in `commands.py` + `live/agent.py` streaming, validation + one repair attempt in `brain/loop.py`, popover Copy/Save reusing the Insert answer UI. Parser tests in `tests/test_commands.py`.
