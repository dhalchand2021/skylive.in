# Issue #1609 — feat: optional outbound webhook/callback tool (as MCP client) in Live mode to wake external agents

- Upstream: https://github.com/walidboulanouar/freefall/issues/1609
- Status: **triage**

## Verdict

Feature request: outbound MCP client in Live mode - a webhook/callback
tool so the model can wake external agents (the repo is MCP-server only
today). New tool surface + trust questions (which servers may be called,
what data leaves) - roadmap design, same class as #829's `acp:`.

## Response draft

Outbound MCP is the mirror image of what exists: before building it, the
trust list matters most - an `allowed_mcp_servers` setting (user config
only, like allowed_providers in egress.py) and tools that never include
screens unless the server is opted in. With that scoping written down,
the transport is straightforward; happy to review a design PR.
