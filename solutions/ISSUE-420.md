# Issue #420 — Add 0G Private Computer as a provider

- Upstream: https://github.com/walidboulanouar/freefall/issues/420
- Status: **triage**

## Verdict

Provider request: 0G Private Computer's OpenAI-compatible router
(`https://router-api.0g.ai/v1`, one `ZG_API_KEY`). Freefall's provider layer
is OpenAI-compatible at the HTTP level (`providers/_http.py`), and the
custom-endpoint settings from PR #581 cover base URL + key entry, so a
first-class `0g:` alias is mostly naming/defaults rather than new
transport.

## Response draft

Since the endpoint speaks the OpenAI protocol, you can point the generic
OpenAI-compatible settings at `https://router-api.0g.ai/v1` with your
ZG_API_KEY today (custom endpoints, PR #581). A dedicated `0g:` provider
alias with the model catalogue would be a thin adapter - happy to review a
PR that adds it alongside the other named providers.
