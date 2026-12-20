# Issue #422 — Instant commands turn right-clicks and double-clicks into single left-clicks with tabs or nonbreaking spaces

- Upstream: https://github.com/walidboulanouar/freefall/issues/422
- Status: **already fixed**

## Verdict

Instant-parser bug: a tab or nonbreaking space between `right`/`double` and
`click` planned a single left click. The current `src/freefall/instant.py`
already normalises those separators before matching - the code comment at
`src/freefall/instant.py:320` cites this issue directly ('press\tt cmd+t'
must not reach the model), and the parser tests cover the glued/tabbed
forms. Verified on this tree: the phrases parse as the intended clicks, not
as a bare `click`.

## Response draft

Already fixed on main: the instant parser normalises tabs and nonbreaking
spaces between the verb and `click` before matching (see the #422 note in
`src/freefall/instant.py`), so `right<TAB>click` plans a right click and the
paste case no longer degrades to a left click. Thanks for the precise
reproduction - a test already covers it.
