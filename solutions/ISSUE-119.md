# Solution — upstream #119: Live without a Gemini key drops the session; brain.log is wiped on each brain start; CLT-only build fails on the macOS 27 SDK

Upstream: https://github.com/walidboulanouar/freefall/issues/119 · Repo: `walidboulanouar/freefall` · Status tracked in [`SOLUTIONS.md`](../SOLUTIONS.md)

---

**Solution sweep — issue analysis against current `main`.**

**Status: all three problems fixed (1–2 on upstream `main`, 3 by this sweep).**

1. **Live without a Gemini key no longer kills the session.** `Session.live_start` wraps `make_backend(...)` *and* `agent.start()` in one `try` — `ProviderError: no Gemini API key` is caught, redacted, emitted as `live.state {on: false, error: "ProviderError: no Gemini API key (set GEMINI_API_KEY)"}`, and raised as `LiveStartError(ValueError)` which the websocket handler handles (`server/__init__.py` `except (ValueError, ...)`), so the session stays open and the app shows the reason instead of "Not reachable" reconnect loops. Coverage: `tests/test_live_late_disconnect_1374.py` asserts `live.state` comes back with `on: False, error: 'no Gemini API key'` while the session stays up; `tests/test_live.py` covers the other startup failures.
2. **brain.log is no longer wiped on restart.** `BrainProcess.swift` now calls `BrainLogs.rotate(log)` before attaching the pipe: *the last run's log moves to `brain.1.log` first, so a restart after the brain stopped keeps the error that stopped it* — plus owner-only 0600 permissions.
3. **CLT-only build on the macOS 27 SDK** — fixed in this sweep (`scripts/install.sh`, commit `f7be71b` on the sweep branch): after the Swift 6 check it verifies the active toolchain has `libSwiftUIMacros.dylib`; if not and Xcode is installed it exports `DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer` automatically (xcode-select untouched), otherwise it fails with the exact remedy instead of a wall of `StateMacro ... could not be found` errors.

Related history issues named at the end of the report: #97 fixed in #100, #96 fixed (see that issue), #98 (menu-bar "Listening") tracked separately.
