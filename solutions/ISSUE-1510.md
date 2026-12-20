# Issue #1510 — MCP: `freefall_observe` has no element table, and the Linux/Windows clients cannot stay connected for MCP control

- Upstream: https://github.com/walidboulanouar/freefall/issues/1510
- Status: **triage**

## Verdict

Two MCP gaps: `freefall_observe` returns only the JPEG/state (no `#N`
element table the planner gets), and the Linux/Windows clients can't stay
connected for MCP-driven control (session capture/act path assumes the
platform's client). Features/design work across server/MCP and the
clients; roadmap.

## Response draft

Both fair: (1) `freefall_observe` should include the element table the
planner already builds (`ElementTable.lines()`) - a server-side addition
with an offline test; (2) MCP control of the Linux/Windows clients needs
the client's session to accept MCP-held frames/acts, which is client work
per platform. Suggest splitting into two issues; (1) is a good first PR.
