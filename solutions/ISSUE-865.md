# Issue #865 — `open "Google Chrome"wait 1000` accepted as a single app name

- Upstream: https://github.com/walidboulanouar/freefall/issues/865
- Status: **fixed on this branch** (parser side)

## Verdict

Reproduced exactly as the issue reports: `parse_line('open "Google Chrome"wait
1000')` returned a Command with `text = '"Google Chrome"wait 1000'` — quotes
kept, the glued `wait` inside the app name, which then failed the lookup.
`open "a" "b"` even mangled to `a" "b`.

## Fix

`src/freefall/commands.py`, `parse_line` STRING_VERBS branch: when a quoted
string closes before the end of the line, look at what follows:

- a trailing `;` / `,` (statement terminator models append) → unchanged;
- an apostrophe inside the quotes (`say 'it's fine'`) → unchanged;
- an injected quote (`point "a""`, the code-point sweep) → unchanged;
- **a second complete quoted string** (`open "a" "b"`) or **a trailing
  command verb** (`… "Google Chrome"wait 1000`, `say "msg"; done "ok"`) →
  `Rejected("… has text after the closing quote: write one command per
  line")`, so the model retries instead of the parser guessing the boundary.

Supporting helper `_quote_close()` finds the matching close quote with the
same backslash-escape rules as `_unquote`. Unquoted lines (`open My App now`)
are untouched: only quoted-target glue is refused, as the issue asked.

## Test

- `tests/test_commands.py::test_a_command_glued_after_a_quoted_target_is_rejected`
- `tests/test_lines_parity_fixture.py` (the frozen line-parity fixture and
  the code-point sweeps) still pass byte-for-byte — no accepted line changed
  parsing, only glued-command lines became Rejected.
