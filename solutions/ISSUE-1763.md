# Issue #1763 — freefall desktop (MacOS, Windows, Linux): glued multi-command lines: `move 100 200 click 300 40`, `wait 500 click 10 20`, `press enter tab` (only presses Return)

- Upstream: https://github.com/walidboulanouar/freefall/issues/1763
- Status: **partially fixed**

## Verdict

Three shapes were reported:

1. `move 100 200 click 300 40` and `wait 500 click 10 20` - ALREADY FIXED
   on this branch by the #1052 work (commit `ac8c039`): a second command
   glued past the verb's own arguments is refused with 'send one command
   per line'. Verified: both now parse to `Rejected(reason='send one
   command per line')`.
2. `press enter tab` - still parses to `keys=['return']`; `tab` is
   silently dropped. An attempt to refuse the extra key landed in commit
   `bd1035f` and was REVERTED: `press command shift t` and annotation
   tails like `press #5 (button ...)` are pinned by the Python/Rust
   parity fixture (`clients/brain/lines/tests/fixtures/lines_cases.json`),
   and a grammar change there requires regenerating the fixture AND the
   Rust parser following - Rust cannot be built or verified in this
   environment, so a Python-only change would ship a known parity break.
3. The curly-quote half of the same commit (#1768) was reverted for the
   same reason.

## Response draft

Thanks for the precise list. The move/wait shapes are fixed and covered
by tests. The `press` shape is a grammar decision that has to land on
both parsers: the line parser is shared with the Rust brain and pinned
by a parity fixture, so refusing the extra key needs a fixture
regeneration plus the Rust change in the same PR (and `press command
shift t` shows why - it is the same shape as `press enter tab`, and the
fixture currently records the drop). If you want to take that PR, the
Python half is: refuse a non-annotation tail in the press handler with
'join simultaneous keys with +', run `make parity-fixtures`, and mirror
the rule in `clients/brain/lines`.
