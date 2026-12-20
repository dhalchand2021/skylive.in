# Issue #2073 — post_json raises raw JSONDecodeError on a 2xx non-JSON response

- Upstream: https://github.com/walidboulanouar/freefall/issues/2073
- Status: **fixed on this branch**

## Verdict

Confirmed: `post_json` returned `resp.json()` straight, so a 2xx with
an HTML body (captive portal, misconfigured base URL) raised raw
json.JSONDecodeError past the ProviderError handling every other failure
goes through (the >=400 path right above wraps with host, status and
retry-after).

Fixed on this branch (commit `1ffc6e1`): the decode is wrapped -
ProviderError with host, status and 'response is not JSON', matching the
error path's type so retry and user-facing message logic apply. Test:
`tests/test_model_blip_retry.py::test_a_2xx_non_json_reply_is_a_provider_error_not_a_decode_error`.

## Response draft

Fixed: a 200 with an HTML login page now raises ProviderError like any
other provider failure instead of escaping as JSONDecodeError - one
failure type for callers, as you asked. Status is carried so blip logic
can decide (a 200 is not retried as a server blip; it surfaces to the
user with the host named). Thanks for the captive-portal framing; that
is exactly the case users hit on hotel Wi-Fi.
