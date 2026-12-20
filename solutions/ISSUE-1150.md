# Issue #1150 — Instant commands: match common Brazilian Portuguese phrases

- Upstream: https://github.com/walidboulanouar/freefall/issues/1150
- Status: **triage — contributor asked to take it, waiting for maintainer reply**

## Verdict

Same shape as the Spanish table already in `src/freefall/instant.py` and
the Chinese table landed on this branch (#929): exact whole-utterance
phrases for scroll, tabs, zoom, browser-only shortcuts, undo, clicks and
the repeat words, with near misses going to the model. The reporter is a
native pt-BR speaker offering offline tests and CONTRIBUTING compliance —
the standard claim-first ask ("is this welcome as a small PR?").

One design note for whoever implements it: `_SHORTCUT_PHRASES` is the
natural home for the browser-only phrases (they inherit `BROWSER_ONLY` and
`is_browser()` for free); scroll/click/repeat need either new
`_PAGE_SCROLL`-style branches or an exact-phrase table like
`_CN_PHRASES`. Watch the accents: `match()` already NFC-normalises before
the shortcut check, so "próxima aba" written with combining marks matches.
