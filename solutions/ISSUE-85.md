# Solution — upstream #85: Live can run a second action at the same time, mis-reads typed words as failure, and ignores the confirmation countdown

Upstream: https://github.com/walidboulanouar/freefall/issues/85 · Repo: `walidboulanouar/freefall` · Status tracked in [`SOLUTIONS.md`](../SOLUTIONS.md)

---

**Solution sweep — issue analysis against current `main`.**

**Status: all three fixed on current `main`.**

1. **Live can no longer run a second action concurrently** — `Session.live_act` (`src/freefall/server/session.py`) takes the single acting turn *before its first await* via `self.live_turn()`; if another action (typed task, instant command, `task` delegate) holds the slot it returns `busy: another action is running (task stop to cancel it)`. The docstring quotes this issue's exact failure mode (shared `cmd_id`, dropped acknowledgement, double-run retry).
2. **Typed words are no longer read as failure** — `act_failed()` in `src/freefall/live/agent.py` parses only the *brain's trailing outcome group*: a result like `type "busy" (ok)` has outcome `ok` and passes; element text such as `button "Send (ok)"` can't fake success either (fail-closed for unparseable statuses).
3. **Settings ▸ Safety ▸ Countdown controls the pill** — `AppState.countdown` (UserDefaults, clamped 1–10) now flows into `SessionConfig.confirmCountdown` (`AppState.swift`), and `ClientSession.confirmWait(requested: r.countdown_s, limit: confirmCountdown)` waits the **shorter of the brain's 60 s backstop and your Settings value** — 1 s means 1 s. The brain's hardcoded `countdown_s=60` in `WireGate.ask` (`dispatch.py`) is now just that: a backstop.

Tests: `app/Tests/FreefallClientTests/ConfirmPillTests.swift` (pill honours the Settings countdown), `tests/test_live.py` (`act_failed` cases including `type "busy"`), `tests/test_gate_*.py` for the gate/confirm path.
