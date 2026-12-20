# Issue #2528 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2528
- Status: **fixed on this fork**

## Verdict

`test_pooled_client_is_not_reused_across_event_loops` passed both HTTP
requests but the process exited 1 under `-W error`: each `asyncio.run`
left its pooled `httpx.AsyncClient` (and its loopback socket) to the GC,
and CPython's unclosed-transport/socket ResourceWarnings were raised at
cleanup - two clients, four warnings, exit 1.

Fixed in tests/test_http_client_loops.py only (no runtime pooling change):
`call()` keeps the exact client `post_json` uses (same `_origin` key), the
test still makes both requests on two event loops and still asserts the
clients are distinct - closing the first client before the second lookup
would let the pool replace it and hide the missing event-loop check - and
the `finally` closes each client on the loop that owns it (a cross-loop
close leaves the transport half-closed) before dropping closed pool
entries.

The file passes `-W error` end to end (exit 0), and the regression
protection - no cross-loop reuse - is unchanged.

## Response draft

Fixed (test-only): both requests and the distinct-client assertion stay
exactly as they were; the test now closes each pooled client on its own
event loop after the second request, so no unclosed transport or socket
outlives it. `pytest -q -W error tests/test_http_client_loops.py` exits 0.
