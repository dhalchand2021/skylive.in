# Upstream #158: Use MCP servers as tools, through the same safety gate

https://github.com/walidboulanouar/freefall/issues/158 · Status: **feature request (help-wanted enhancement) — not implemented on current main**

---

**Verdict:** Partial: Freefall **is** an MCP *server* (`src/freefall/mcp/`, `freefall mcp`), but it does not **call external MCP servers** as planner tools.

**Where a PR would start:** brain-side MCP client session per config `[mcp_servers]`, expose tools to the planner as guarded pseudo-lines (`tool <name> <json>`) routed through the same `SafetyGate` verdict path with `risk 1.0` on writes; egress allowlist integration mandatory (`privacy.py`).
