# Upstream #134: Open web links and new mail drafts with `open`

https://github.com/walidboulanouar/freefall/issues/134 · Status: **already fixed on main**

---

**Evidence:** `src/freefall/open_links.py` (`instant_link`, `link_error`) + `tests/test_open_links.py` + `tests/test_open_links_release_checks.py`; wired into `instant.match()` (the `open <addr>` branch) and the release checks. `freefall open`/`open_links` covers mail-draft `mailto:` too.
