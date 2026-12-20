# Issue #1902 — Please Add Antigravity Models

- Upstream: https://github.com/walidboulanouar/freefall/issues/1902
- Status: **triage**

## Verdict

Provider request: Antigravity models (Google's subscription) as a
provider alongside ChatGPT Plan. Provider integrations are keyed by
vendor + API shape; this needs an endpoint/key contract for Antigravity
before code.

## Response draft

Plausible addition - if Antigravity exposes an OpenAI-compatible
`/v1/chat/completions` endpoint, it is a provider entry (base URL, key
env name, alias) rather than new plumbing; if it speaks Gemini's shape,
it reuses the gemini client. The missing piece is the public API
contract: endpoint, auth header and model ids. If you can link the docs
or a curl example, wiring it up is a small PR - the openai-compatible
provider is the template.
