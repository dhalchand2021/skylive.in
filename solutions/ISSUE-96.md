# Solution — upstream #96: Failed tasks always show "Task ended without verification"; model errors are never shown or logged

Upstream: https://github.com/walidboulanouar/freefall/issues/96 · Repo: `walidboulanouar/freefall` · Status tracked in [`SOLUTIONS.md`](../SOLUTIONS.md)

---

**Solution sweep — issue analysis against current `main`.**

**Status: fixed on current `main`.**

`Session.plan` no longer sends one blanket message. `failure_message()` in `src/freefall/server/session.py` builds it from the status, with `redact()` applied and a 300-char cap:

- `error` → `Model call failed (<model>): <redacted reason>` (or `Task failed: <reason>`) — `RunResult.error` finally reaches the overlay,
- `max_turns` → `Stopped after N turns without finishing`,
- `timeout` → `Task exceeded its time limit`,
- `stuck` → per-reason text (repeat guard / refusals),
- `stopped` → `Task stopped`,
- `unverified` → the old *"Task ended without verification"* is kept **only here**, plus the reason.

The same text is saved as the History note (`failure_note()`), and failed runs log a redacted line to stderr → brain.log (the app brain's `printer` no longer swallows failures). The `except Exception` branch logs the exception too.
