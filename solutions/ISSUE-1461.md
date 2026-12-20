# Issue #1461 — Decider: plug a local typed-decision model in over loopback HTTP (http: decider)

- Upstream: https://github.com/walidboulanouar/freefall/issues/1461
- Status: **triage**

## Verdict

Feature request: an `http:` decider that posts typed yes/no/risk questions
to a user-served loopback classifier, alongside `local` and `nemotron`.
The decider interface already supports pluggable backends and egress.py
treats loopback self-hosted servers as local, so the shape is known -
roadmap work: protocol definition (question schema, response format),
config surface, and offline tests.

## Response draft

The seam exists (decider backends + loopback-is-local in egress.py), so
an `http:` decider is mostly protocol design: a small POST with the
question set and image, JSON answers back, fail-closed to `local` on
errors. Suggest writing the request/response schema here first (or on
#165), then a PR with offline tests using a stub server - no new
dependency needed beyond httpx.
