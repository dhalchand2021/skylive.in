# Issue #980 — Remote provider requests keep using an unavailable proxy after settings change

- Upstream: https://github.com/walidboulanouar/freefall/issues/980
- Status: **fixed on this branch**

## Verdict

Reproduced by inspection: `src/freefall/providers/_http.py` cached pooled
clients by base URL only, and httpx resolves `http_proxy`/`https_proxy`
once at client creation - after the environment's proxy changed, every
later request kept dialling the dead route (the reporter's table: A works,
switch to B gives ConnectError, fresh pool gives B).

Fixed on this branch (commit `47e4d3e`):

- `_proxy_snapshot()` - now `_proxy_route()` - folds the eight proxy/no-proxy
  environment variables into the pool key for non-loopback bases, so a
  changed route creates a fresh client; the stale one is dropped and
  GC'd exactly like a finished loop's client already was.
- Loopback bases keep an empty route key (`trust_env=False`), so local model
  pools never churn when a proxy env var changes.
- Tests: `tests/test_http_proxy_route.py` (route change -> new client, loop
  stable while settings are stable, loopback immune), plus the pre-existing
  `test_http_client_loops` / `test_provider_sse` suites pass unchanged.

## Response draft

Confirmed and fixed: the pool key now includes the proxy environment
(http/https/all/no_proxy), so after you change `http_proxy` the next request
builds a client on the new route instead of reusing the dead one. Loopback
model pools are deliberately exempt (they never trust the env). In-flight
requests are untouched, and no replay happens - matching your proposed
scope. Thanks for the precise repro table; the regression tests mirror it.
