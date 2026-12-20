# Issue #1048 — brain prints "listening" before the bind; port clash with Docker Desktop

- Upstream: https://github.com/walidboulanouar/freefall/issues/1048
- Status: **partially fixed on this branch** (brain side; the client's 404 hint is the Rust client)

## Verdict

The brain-side half was real: `cmd_serve` printed
`brain listening on ws://…` **before** `asyncio.run(serve(...))` bound the
socket, so a port in use showed "listening" and then
`error: port 8765 is already in use`, exit 2 — the confusing sequence the
issue reports.

## Fix

- `src/freefall/server/__init__.py`: `serve(host, port, cfg, *,
  on_listening=None)` — the callback fires **inside** the `async with
  listen(...)` block, i.e. only after the WebSocket server socket is bound.
- `src/freefall/cli.py`: the pre-print is gone; the CLI passes
  `on_listening=lambda: print("brain listening on ws://…")`, so a busy port
  errors out without ever claiming to listen.

The client-side half of the issue (on a non-101 handshake response, name
"something other than a Freefall brain answered on 127.0.0.1:8765; start
the brain with --port and pass --brain") lives in the Rust client
(`clients/`) and is not covered here.

## Test

- `tests/test_firstrun.py::test_serve_explains_a_busy_port_on_any_platform`
  now also asserts `brain listening` never appears for the busy port.
- `tests/test_firstrun.py::test_serve_signals_listening_only_after_the_socket_is_bound`
  — a real `serve` on a busy port raises without firing the callback; on a
  free port it fires exactly once.
- Existing serve-stub tests updated to fire `on_listening` like a real bind
  (`test_firstrun`, `test_hosted_services_disclosed_1250`,
  `test_first_model`).
