# Issue #1768 — Curly quotes inside type text get flattened: `type "It's „gut“"` types straight quotes

- Upstream: https://github.com/walidboulanouar/freefall/issues/1768
- Status: **triage**

## Verdict

Confirmed as described: `_clean` straightens smart quotes over the whole
line before parsing, so curly quotes inside the double-quoted type text
are flattened to `"`.

But that straightening is the CANONICAL grammar, shared with the Rust
line parser and pinned by the parity fixture
(`clients/brain/lines/tests/fixtures/lines_cases.json` records
`type "a\u2018b"` -> text `a'b`). An attempt to straighten only outside
quotes landed in commit `bd1035f` and was REVERTED: the parity test
failed on 7 fixture lines plus the code-point sweeps, and a Python-only
deviation would break Python/Rust parity that this environment cannot
re-verify (no cargo).

The fix, if wanted, is a grammar change on both parsers: preserve
`\u2018\u2019\u201c\u201d\u201e` inside double-quoted text in
`freefall-lines` (Rust) and in `commands.py`, regenerate the fixture, and
ship both in one PR. Until then the behaviour is 'dictation-style
normalisation everywhere'.

## Response draft

You read the code right - and the behaviour is deliberate at the
grammar level: the same straightening is implemented in the Rust brain
and pinned by a parity fixture, so changing the Python side alone would
make the two parsers disagree. The real fix is a small grammar change on
both sides (keep curly quotes inside double-quoted text, normalise
outside), a fixture regeneration and the Rust mirror in one PR - happy to
review that. Workaround today: none through `type`; the model can write
the equivalent straight quotes, or a future `\\u2018` escape in the
unquoter would give an explicit way to type them.
