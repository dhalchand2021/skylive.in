# Issue #2273 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2273
- Status: **triage**

## Verdict

Confirmed gap, fix identified, blocked on the parity fixture: act/keys.py:173
maps delete to forwarddelete only when the brain process runs on Windows,
so the Windows gate rule (gate.py:1890 WINDOWS_CONFIRM_COMBOS =
[{"shift", "forwarddelete"}]) fires only for a Windows brain; a Windows
session whose brain runs elsewhere sends shift+delete and is allowed.

The prepared fix is one line - append {"shift", "delete"} to confirm_combos
when self.platform == "windows" - but it changes the verdict of 83 cases in
clients/brain/gate/tests/pending_rust.json, and
tests/test_gate_parity_fixture.py::test_every_rule_case_gets_the_same_verdict
is the cross-language contract: the fixture can only be regenerated in the
dev repo with cargo (make parity-fixtures), which this environment does not
have (#2301's rule: no fixture regeneration without cargo).

## Response draft

Blocked: apply the one-line combo addition together with a regenerated parity fixture in the dev repo (make parity-fixtures && make test-gate-parity), then list the cases Python is now stricter on.
