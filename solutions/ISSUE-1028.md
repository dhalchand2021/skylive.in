# Issue #1028 — Port #298 and #322 rules to Rust safety gate (freefall-gate)

- Upstream: https://github.com/walidboulanouar/freefall/issues/1028
- Status: **needs platform**

## Verdict

Porting task: two Python safety-gate rules (#298, #322 - backslash
continuation joining across LINE_BREAKS including CRLF before DENY_TEXT)
are still unported in the Rust gate; `clients/brain/gate/tests/pending_rust.json`
tracks them. The work is in the `freefall-gate` Rust crate, which cannot be
built or tested in this environment (no cargo).

## Response draft

Correct that they're still pending (`pending_rust.json` lists #298 and
#322). The port itself is mechanical - join continuations in
`Rules::text_rules` before the deny scan, CRLF included - but every gate
change needs the Rust test suite to prove parity with the Python gate.
Needs a contributor with cargo; the pending file is the right checklist.
