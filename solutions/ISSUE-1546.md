# Issue #1546 — Feature request: Support Gemini Decision 2 as a decision/pre-screening model

- Upstream: https://github.com/walidboulanouar/freefall/issues/1546
- Status: **triage**

## Verdict

Feature request: a `gemini-decision-2` decider backend over the Gemini
Decisions API with the existing GEMINI_API_KEY. New vendor adapter in the
decider layer (endpoint, request/response mapping, offline tests) -
roadmap feature, like other named deciders.

## Response draft

Plausible addition - the decider layer already wraps per-vendor APIs
(nemotron being the closest shape). Before code: confirm the Decisions
API's request schema for our question batch (risk/for-me/done) and its
latency budget, since the decider sits on the hot path. A PR with a stubbed
transport test in the nemotron style would be welcome.
