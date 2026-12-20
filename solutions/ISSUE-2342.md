# Issue #2342 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2342
- Status: **triage**

## Verdict

Feature request: a read-only event stream (WebSocket or socket) that local
programs - captions, overlays, status lights - can follow, without the full
MCP control channel (one client, request/response, and it can act on the
machine).

## Response draft

Feature request - needs a maintainer decision on transport and auth (loopback-only? token?) before implementation; the brain already emits every say/label event internally, so the stream is mostly a fan-out of what Hub publishes.
