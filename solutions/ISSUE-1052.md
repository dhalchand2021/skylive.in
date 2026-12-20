# Issue #1052 — a second command on the same line is silently dropped for move, drag, scroll and wait

- Upstream: https://github.com/walidboulanouar/freefall/issues/1052
- Status: **fixed on this branch**

## Verdict

Reproduced exactly: `parse_line("scroll 10 20 0 -5 click 30 40")` returned the
scroll and threw the click away with no rejection the model could see. Same
for `move 10 20 type hello`, `drag 1 2 3 4 click 5 6`,
`double 10 20 press return`, `wait 500 click 10 20`. `click` and `press`
already rejected trailing commands; these five verbs did not.

## Fix

`src/freefall/commands.py` adds `_glued_command(tail)` and calls it in the
`move`/`double`, `drag`, `scroll` and `wait` branches with the tokens past
the verb's own arguments:

- the tail starts with `[` or `(` → the brain's own annotation
  (`move 10 72 [release where pressed]`, `drag 10 16 70 74 (button "Delete selected")`)
  keeps parsing, since the parity fixture records those;
- any tail token that resolves to a command verb (through `VERB_ALIASES`)
  → `Rejected("send one command per line")`, the same reason `click` and
  `press` already use;
- anything else keeps its old reading, so no accepted line changes shape.

## Test

`tests/test_commands.py::test_a_second_command_on_the_same_line_is_rejected_not_dropped`
covers all five issue repros plus both annotation forms; the frozen line
parity fixture and code-point sweeps still pass unchanged.
