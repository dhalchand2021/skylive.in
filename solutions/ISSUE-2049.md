# Issue #2049 — A TLS error on the model call (`ssl.SSLError`) ends the task with no retry

- Upstream: https://github.com/walidboulanouar/freefall/issues/2049
- Status: **fixed on this branch**

## Verdict

Confirmed with the reporter's deterministic repro: `blip_delay` walks
the exception chain through httpx's network set (TimeoutException,
ConnectError, ReadError, RemoteProtocolError) but a raw
`ssl.SSLError: SSLV3_ALERT_BAD_RECORD_MAC` reaching the brain unwrapped
returns None - no retry, task ends, even though nothing had run that
turn. Twice in 56 Anthropic calls in their session.

Fixed on this branch (commit `1ffc6e1`): `_network()` treats
`ssl.SSLError` as a blip too (stdlib-only import, keeping the
gate-imports-us constraint). Raw and wrapped forms now retry identically;
non-network OSErrors still do not. Test:
`tests/test_model_blip_retry.py::test_a_raw_ssl_error_is_a_blip_too`.

## Response draft

Fixed: a raw ssl.SSLError now takes the same one safe retry as the
httpx-wrapped form - a TLS alert before any line ran is exactly the
transient the blip path exists for. Your offline repro (raw vs wrapped
blip_delay) is the test. Thanks for the log excerpts showing the retry
was safe at that point; that 'nothing had run yet' condition is what the
one-retry-per-turn guard already encodes.
