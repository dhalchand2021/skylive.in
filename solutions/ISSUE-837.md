# Issue #837 — MCP observation and task queries can hang on an unresponsive brain control connection

- Upstream: https://github.com/walidboulanouar/freefall/issues/837
- Status: **fixed on this branch** (the proposed query-only deadline)

## Verdict

Real: `Bridge.call` in `src/freefall/mcp/__init__.py` waited on
`writer.drain()` and `reader.readline()` with no deadline once connected
(only the Windows connect had a 5 s timeout). An open-but-silent control
connection hung `freefall_observe`, `freefall_tasks` and
`freefall_task_status` until the caller cancelled.

## Fix

Queries (`observe`, `tasks`, `task_status`) get one `asyncio.timeout`
covering drain + response read; expiry raises
`ValueError("Brain control query timed out")`, the writer closes, there is
no retry and no local-session fallback (the request may have reached the
brain — outcome unknown). `act` / `run_task` / `set_mode` / `stop` / `decide`
are deliberately unchanged: a 60 s confirmation wait must not be cut off.

```python
budget = asyncio.timeout(QUERY_DEADLINE) if op in QUERY_OPS else nullcontext()
async with budget:
    writer.write(...)
    await writer.drain()
    response = json.loads(await reader.readline())
except TimeoutError:
    raise ValueError("Brain control query timed out") from None
finally:
    writer.close()
```

`QUERY_DEADLINE = 10.0` is a module constant so tests can shrink it.

## Test

`tests/test_mcp_query_deadline.py` (5 tests): silent reader, stalled drain
(1 MB request against a server that never reads), normal reply, external
cancellation stays `CancelledError` (not a timeout), and `act` gets no query
deadline. Runs in <2 s.
