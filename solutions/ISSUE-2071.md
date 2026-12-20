# Issue #2071 — TOML config accepts nan/inf floats, risk_threshold = nan disables confirmations

- Upstream: https://github.com/walidboulanouar/freefall/issues/2071
- Status: **fixed on this branch**

## Verdict

Confirmed: `_checked` accepted nan/inf for TOML float fields while
`_coerce` refuses them from the environment - risk_threshold = nan made
`risk >= threshold` always false, silently disabling the confirmation
gate.

Fixed on this branch (commit `ead461f`): the float branch applies
`math.isfinite` after conversion (config.py already imported math for
the env path), so TOML and env agree. Ints for float fields still pass.
Test: `tests/test_config_errors.py::test_toml_float_fields_reject_nan_and_inf`.

## Response draft

Fixed: TOML float fields now reject nan/inf exactly like the env path,
so `risk_threshold = nan` is a config error instead of a confirmation
gate that never fires. The two-line fix you proposed was right; thanks
for noting the asymmetry with _coerce.
