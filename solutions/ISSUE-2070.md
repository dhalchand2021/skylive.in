# Issue #2070 — Boolean env vars silently turn safety settings off on a typo

- Upstream: https://github.com/walidboulanouar/freefall/issues/2070
- Status: **fixed on this branch**

## Verdict

Confirmed - and a duplicate of #1758, which is fixed on this branch
(commit `c9d050b`): `_coerce` read every non-true spelling as False
without stripping, so FREEFALL_DRY_RUN=treu silently disabled dry-run.
Booleans now parse strictly both ways (1/true/yes/on, 0/false/no/off)
with the surrounding spaces stripped, and anything else raises
ConfigError naming the variable - the same contract as the integer and
float paths the reporter compares against.

Test: `tests/test_config_validation.py::test_boolean_values_are_stripped_and_strict`.

## Response draft

Fixed (as #1758): booleans are now strict like the numeric settings -
a typo is a config error that names the variable instead of silently
reading as off, and '1 ' with a stray space still means on. The safety
settings you called out (dry_run, confirmations) can no longer be
switched off by a misspelling. Thanks for the direct _coerce repro;
it is the test.
