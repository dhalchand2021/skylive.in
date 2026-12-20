# Issue #829 — Use ACP agents as the planner (`acp:` provider, like `chatgpt:`)

- Upstream: https://github.com/walidboulanouar/freefall/issues/829
- Status: **triage**

## Verdict

Feature request: an `acp:` provider that plans through any Agent Client
Protocol agent (Claude Code via Zed's adapter, etc.), like `chatgpt:` does
for Codex. Same trust questions as `chatgpt:` (what tools can the agent
reach, what's sandboxed) plus a new stdio JSON-RPC transport - roadmap
design work.

## Response draft

`acp:` would be a natural sibling to `chatgpt:` - one adapter, many
agents. Before code, the design needs the same two answers `chatgpt:` had:
which tool surface the agent can reach, and what stops it acting outside
the safety gate. Suggest writing that up here (or on #165) and treating the
stdio transport as the easy part.
