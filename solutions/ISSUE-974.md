# Issue #974 — Brain shutdown waits for active local control requests

- Upstream: https://github.com/walidboulanouar/freefall/issues/974
- Status: **already fixed on main**

## Verdict

The proposed lifecycle is in the tree: `Hub` tracks in-flight control
handlers (`_control_tasks`, added in `server/__init__.py`), exposes
`cancel_control()`, and `serve()` runs it **before** the control server
context closes:

```python
finally:
    # Before the control server closes: it would wait for them.
    await hub.cancel_control()
```

Handlers deregister themselves in `finally` and `cancel_control` skips the
calling task (no self-cancellation) — exactly the prototype the issue
describes. On Python 3.12 (`asyncio.Server.wait_closed()` waits for active
connections) this removes the ~5 s shutdown delay. Reply-only.
