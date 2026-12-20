# Solution — upstream #73: Live mode fails behind a system SOCKS proxy (python-socks missing), and the error is hidden as "Invalid event or busy session"

Upstream: https://github.com/walidboulanouar/freefall/issues/73 · Repo: `walidboulanouar/freefall` · Status tracked in [`SOLUTIONS.md`](../SOLUTIONS.md)

---

**Solution sweep — issue analysis against current `main`.**

**Status: fixed on current `main` (both halves).**

1. **`python-socks` is now a pinned dependency** — `pyproject.toml` ships `"python-socks==3.2.2"` with the comment *"websockets needs this adapter when the OS selects a SOCKS proxy"*, so `websockets==15.0.1` can dial `wss://` behind a system SOCKS proxy without the `ImportError`.
2. **`Session.live_start()` no longer hides the real error** — `src/freefall/server/session.py` now wraps `make_backend(...)` *and* `agent.start()` in one `try`:
   - the original exception is printed redacted to stderr (brain.log): `Live startup failed (<provider>): <Type>: <message>`,
   - the client gets `live.state error=<short reason>` (e.g. `python-socks is required...`, `ProviderError: no Gemini API key`) instead of a bare `bad_event`,
   - and the failure raises `LiveStartError` (a `ValueError`) so the WebSocket handler keeps the session open instead of dropping it (related to #119).

Regression coverage: `tests/test_live.py` (~line 1361) simulates exactly this `ImportError: python-socks required for socks5://...` and asserts the reason reaches the error event and brain log **without leaking proxy credentials**; `tests/test_egress_allowlist.py` and `tests/test_live_late_disconnect_1374.py` cover the other refusal paths.
