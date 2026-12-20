# Issue #1533 — ChatGPT plan: `codex login` is ignored until the brain restarts

- Upstream: https://github.com/walidboulanouar/freefall/issues/1533
- Status: **already fixed**

## Verdict

`codex login` after brain start was ignored until restart because
`CodexClient.start()` read `account/read` once and cached it. Current main
already handles it: a client with no account is never cached -
`src/freefall/providers/chatgpt.py` closes it and raises 'not signed in',
with the comment 'A signed-out app-server is never kept: it read the login
once at start, so after `codex login` the next request must start a new one
to see it (public #1533)'. The next request after login therefore starts a
fresh app-server that sees the new session.

## Response draft

Fixed on main: a signed-out Codex app-server is no longer reused - the
next request after `codex login` starts a fresh one and sees the login
(the comment in providers/chatgpt.py cites #1533). Try current main; if the
first request after login still fails, tell us which error line you get -
the second one should succeed at latest.
