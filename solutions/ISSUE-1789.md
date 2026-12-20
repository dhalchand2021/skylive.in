# Issue #1789 — Planner retries the same turn twice when a parse error comes back as HTTP 500

- Upstream: https://github.com/walidboulanouar/freefall/issues/1789
- Status: **triage**

## Verdict

Planner-retry boundary: an XML parse error delivered as HTTP 500 in a
200 stream led to a third call on the same turn after two identical
failures - the reporter's repro shows the retry budget counting differently
for stream-level 500s. The blip-retry design (one retry, only before any
line ran) needs the500-in-stream case pinned before changing counters.

## Response draft

The invariant is 'one retry per turn, only before a line ran' - a 500
that arrives mid-stream should hit the same counter as a ProviderError.
Your repro script is the right regression test; if you'd like, turn it
into a pytest with the existing helpers and we'll make the retry counter
shared across both failure paths.
