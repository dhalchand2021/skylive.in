# Issue #928 — a refused line stops the task with only "command failed or denied"

- Upstream: https://github.com/walidboulanouar/freefall/issues/928
- Status: **fixed on this branch** (brain side; the History step row is the app's Swift side)

## Verdict

Real: the app's brain (`SessionBrain`, `stops_on_refused_line = False`) let
every non-recoverable refusal fall into
`self.killswitch.trigger("command failed or denied")` in
`src/freefall/server/dispatch.py` — one constant replaced the client error
code, the gate's verdict reason and the verb, in the overlay, the History
note and `brain.log`. (The gate already appends " (not confirmed)" to a
declined confirmation's reason in `SafetyGate.finalize`.)

## Fix

1. `src/freefall/brain/loop.py`: the gate verdict's reason is now recorded
   as `timing.extra["verdict_reason"]` next to `timing.extra["verdict"]`
   (main path and fast-path fallback).
2. `src/freefall/server/dispatch.py`: new `_refused_reason(cmd, error,
   timing)` builds the stop reason:
   - client error → `press return failed (command code)`
   - declined confirmation → `press return was not confirmed (the focused
     element is unknown)`
   - gate deny → `click 4 6 denied (deletes: everything on the desktop)`
   - typed text appears as `type [redacted]` (same rule as the repeat
     guard), and the whole string passes through `redact()`.
   The type-too-long stop now uses its specific refusal text instead of the
   constant.

The Swift side of the issue (recording a failed History step for
`computer.safety.finished` with `outcome: "block"`) needs an app change and
is out of scope for this Python-side fix.

## Test

`tests/test_gate_preview.py`:
- `test_a_declined_line_stops_with_the_line_and_its_reason` — end-to-end
  declined confirmation now reports
  `Task stopped: click 4 6 was not confirmed (risk 0.90 >= 0.6)`
- `test_refused_reason_names_the_verb_error_or_gate_reason` — all branches
  including the typed-text redaction.
