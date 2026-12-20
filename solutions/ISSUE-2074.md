# Issue #2074 — Short proxy passwords are not scrubbed outside URL form

- Upstream: https://github.com/walidboulanouar/freefall/issues/2074
- Status: **fixed on this branch**

## Verdict

Confirmed: `redact` applied `_MIN_SECRET_LEN` (8) to proxy passwords
and extra values as well as configured secrets, so a 6-character proxy
password in 'proxy auth failed for password abc123 retry' leaked
verbatim while the URL form was scrubbed.

Fixed on this branch (commit `9ccbd05`): the floor now applies only to
configured secrets (where a short value would scrub ordinary words);
proxy passwords from the environment and caller-named `extra` values are
known credentials and are scrubbed at any length. Test:
`tests/test_redact.py::test_short_proxy_passwords_are_still_scrubbed`.

## Response draft

Fixed: proxy passwords and explicit extra values skip the length floor
and are scrubbed at any length, while a short configured key still keeps
the floor so it cannot eat ordinary words. Your reasoning - a proxy
password is a known credential, not a guess - is now the code's
comment. Thanks for the precise split between the two classes.
