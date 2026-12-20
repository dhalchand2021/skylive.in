# Issue #929 — Instant commands: match common Simplified Chinese phrases

- Upstream: https://github.com/walidboulanouar/freefall/issues/929
- Status: **fixed on this branch** (first scope from the issue; `open <app>` / `type <text>` / `press <keys>` stay out of scope as the issue proposed)

## Verdict

Real: `match("向下滚动")` and the rest of the issue's examples returned
`None`, so every Chinese request paid for a planner call while `scroll down`
and `atrás` ran locally.

## Fix

`src/freefall/instant.py` adds exact-phrase tables wired into `match()`
inside the same no-quotes guard as the English/Spanish shortcuts:

- `_CN_SCROLL` / `_CN_PAGE` — 6 scroll + 6 page phrases → `Intent("scroll", …)`
- `_CN_SHORTCUT` — 12 phrases mapped to the existing shortcut names, so they
  reuse `_shortcut_keys()` (cmd on macOS, ctrl elsewhere) and the
  `BROWSER_ONLY` + `is_browser()` gate for find/back/forward/reload/new_tab;
  撤销/撤回 (undo) stay global
- `_CN_TAB`, `_CN_ZOOM`, `_CN_CLICK`, `_CN_REPEAT` — tabs, zoom, clicks at
  the pointer, and 再来一次/继续/再滚一点 reusing the 15 s repeat window

`_chinese_instant()` normalises with NFC, strips the polite prefixes
请/帮我/麻烦 and a final 。！, then exact-matches the whole request — Chinese
has no spaces, so the English `_TASKY` word check does not apply; the exact
list is the safe equivalent. A phrase that matches but cannot run here
(browser-only outside a browser, repeat outside its window) returns `None`
and does not fall through to any other reading; anything that is not a
phrase keeps its old path (so near misses like 后退然后搜索 / 刷新一下邮件 go
to the model).

## Test

`tests/test_instant_chinese.py` — 49 tests: all 33 phrases (macOS keys),
browser-only phrases refused outside a browser and with an unknown app,
polite prefixes + final punctuation, 7 near misses, quoted text, English and
Spanish regression, ctrl zoom off macOS, and the repeat window (recent /
missing / stale scroll).
