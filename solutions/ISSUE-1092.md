# Issue #1092 — instant type: curly-quoted text never matches `_quoted`

- Upstream: https://github.com/walidboulanouar/freefall/issues/1092
- Status: **fixed on this branch**

## Verdict

Partly already fixed on main: `_quoted("“hello”")` already returned `hello`
(the `“...”` branch), so `type “hello”` typed `hello`. Two gaps remained:

1. the single curly pair `‘...’` never matched — and `match()` normalises
   the closing `’` to an ASCII apostrophe before `_quoted` runs, so the
   input arrived as `‘hello'`;
2. no test pinned any of it.

## Fix

`src/freefall/instant.py`, `_quoted()`: after the existing `“...”` branch,
accept a curly opener `‘` closed by either `’` or `'`. Mismatched pairs
(`“hello"`) still return None, as the issue asks.

## Test

`tests/test_instant.py::test_curly_quoted_type_text_matches_as_one_string`:
`type “hello”` and `type ‘hello’` both type `hello`; `type “hello"` keeps
the raw text (unquoted).
