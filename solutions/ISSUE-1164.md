# Issue #1164 — MCP clients cannot tell a request for user input from a completed task

- Upstream: https://github.com/walidboulanouar/freefall/issues/1164
- Status: **already fixed on main**

## Verdict

Implemented exactly as the issue proposed: `Session.describe_mcp()`
(`src/freefall/server/session.py:930`) is `describe()` plus an optional
`outcome` field, used only on the MCP read paths (`tasks`, `task_status`,
and the `tasks` list inside `observe`), so the app's `task.updated` schema
is untouched:

- `outcome: "needs_input"` — the run ended on a question (the planner's
  `say` line; `RunResult.status == "asked"`, tracked in `session.asked`)
- `outcome: "completed"` — finished normally
- `outcome: "stopped"` — stopped or refused
- `outcome: None` — still active or queued

`state`, `notes` and `task_id` are byte-identical to before, so existing
clients keep working — the backward compatibility the issue asked for. The
MCP tool docstrings in `src/freefall/mcp/__init__.py` document the field.

## Test

`tests/test_mcp_task_outcome.py` covers the issue's table
(`say "Which folder?"` → `needs_input`, `done "Which folder?"` →
`completed`), the user closing an asked task, and an existing client
reading only the old fields. Reply-only.
