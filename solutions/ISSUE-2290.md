# Issue #2290 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2290
- Status: **fixed on this fork**

## Verdict

SafetyGate.floor's own comment promises that a target whose name says send,
delete, pay or credentials always asks (the floor docstring in gate.py;
brain/prompt.py:340 repeats it to the planner), but the floor only ever
called risky(name) - the credentials class in SENSITIVE_FIELD was consulted
solely by fast_name_ok, where a false match only costs one decider call,
never a confirmation.

Fixed: a narrow, word-boundary-anchored, case-insensitive SENSITIVE_FLOOR
(card/CVV/IBAN/OTP/PIN/seed-phrase/expiry stems) is now consulted by floor
in all three places - the under name, the element names, and the dialog
text. Narrower than SENSITIVE_FIELD on purpose: the floor's own benign-name
tests pin that postcard, Postal code and postal_code must stay quiet
(tests/test_risk_word_forms.py), while Card number, Password and Send ask.
Test: test_the_confirmation_floor_asks_for_credential_field_names in
tests/test_t8_fixes.py.

## Response draft

Fixed on this fork - type into a Card number/CVV/Seed phrase field now confirms; identity-only names still go to the decider as before.
