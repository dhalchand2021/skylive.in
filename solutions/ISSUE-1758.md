# Issue #1758 — A mistyped true/false environment variable silently turns the option off

- Upstream: https://github.com/walidboulanouar/freefall/issues/1758
- Status: **fixed on this branch**

## Verdict

Confirmed: `_coerce` read any non-true spelling as False and never
stripped, so `FREEFALL_CONFIRMATIONS=enabled` or `"1 "` silently switched
confirmations off while `FREEFALL_MAX_TURNS=abc` errored.

Fixed on this branch (commit `c9d050b`): boolean values are stripped and
parsed strictly both ways (`1/true/yes/on`, `0/false/no/off`), anything
else raises `ConfigError` naming the variable - same contract as the
integer settings. Test: `tests/test_config_validation.py::test_boolean_values_are_stripped_and_strict`.

## Response draft

Fixed: booleans now parse like integers - surrounding spaces are
stripped, `enabled` (and any other typo) is a config error that names the
variable instead of silently reading as off. Thanks for spotting the
asmetry with the number settings; the test covers both directions.
