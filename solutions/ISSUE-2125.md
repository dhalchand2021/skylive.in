# ISSUE-2125: Azure provider

- **Upstream:** https://github.com/walidboulanouar/freefall/issues/2125
- **Status:** triage
- **Dates:** reported 2026-12-17

## Summary

"Add Azure as a provider" — Azure OpenAI endpoints (deployment names,
API versions, Entra auth), i.e. a new provider family in
`freefall/providers/`.

## Status: triage

The provider surface already has the seams (HTTP plumbing, catalog,
`providers/base.py` contract) and adding a provider is the README's own
roadmap line ("More providers and decision backends"). No API key or
subscription to develop against exists in this sandbox; landing a
provider we cannot call would be an unverifiable stub.

## Next

Pair with someone holding an Azure OpenAI resource; the provider contract
(`_http.post_json`, health, redaction of keys in traces) is the template.
