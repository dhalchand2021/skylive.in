# Issue #1159 — MCP status can report a stopped task as done after the brain process restarts

- Upstream: https://github.com/walidboulanouar/freefall/issues/1159
- Status: **already fixed on main**

## Verdict

The acceptance criterion — "an old ID must never resolve to a different
run" — is enforced in `Session.call("task_status")`
(`src/freefall/server/session.py:1753`):

```python
t = self.tasks.get(args["id"])
if t is None:
    # Ids are unique per brain, and each brain process starts in its own
    # block, so this is an id from an earlier app session or brain process
    # (or none at all): never another task.
    raise ValueError("unknown task: not started in this app session")
```

Task ids restart per brain process, so client A's saved id from process 1
resolves to `unknown task` in process 2 — never to client B's new id-1
task, which is the cross-run aliasing the issue reproduced. The app-reconnect
behaviour from #1039 stays as it was.

## Test

`tests/test_task_ids_across_sessions.py` pins the id contract (same-session
lookup, the two-app refusal, and unknown ids from an earlier session).
Reply-only.
