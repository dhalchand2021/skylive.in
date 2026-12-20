# Issue #1982 — Linux Background: instant commands plan pointer/key lines the client always refuses

- Upstream: https://github.com/walidboulanouar/freefall/issues/1982
- Status: **fixed on this branch**

## Verdict

Confirmed: on Linux Background, Session still ran `instant.match` and
planned `type hello` as a coordinate line, which the Linux Background
client always refuses (BACKGROUND_REFUSAL) - the task died without the
planner seeing the text it could have handled as `type #N`.

Fixed on this branch (commit `b294e83`): Linux Background sessions skip
the instant path entirely - the text goes to the planner, which sees the
element table. Tests:
`tests/test_instant_linux_background.py` (linux reaches the planner
gate; macos keeps instant commands).

## Response draft

Fixed: on Linux, Background-mode text now reaches the planner instead
of being pre-planned into lines the client must refuse, so `type hello`
becomes a `type #N` against the focused element (or a clear planner
refusal), matching what #1667 already tells the planner about the mode.
Other platforms and modes keep instant commands unchanged - the control
test pins that. Thanks for the exact file:line diagnosis; it made the
one-condition fix obvious.
