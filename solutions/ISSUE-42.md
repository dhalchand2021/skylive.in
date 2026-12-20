# Solution — upstream #42: Windows support (terminal-first)

Upstream: https://github.com/walidboulanouar/freefall/issues/42 · Repo: `walidboulanouar/freefall` · Status tracked in [`SOLUTIONS.md`](../SOLUTIONS.md)

---

**Solution sweep — issue analysis against current `main`.**

**Status: shipped — this can be closed as completed.**

Everything in this issue's scope has landed upstream:

- **Win32 enumeration + `mss` capture** — `clients/windows/src/frame.rs`, `clients/windows/src/win/` (DPI-aware multi-monitor enumeration).
- **`SendInput` behind the executor/safety gate/dry-run** — `clients/windows/src/keys.rs` (tagged `EVENT_TAG` in `dwExtraInfo` so hooks ignore injected events), gate shared with the brain.
- **Low-level hooks for Esc-twice / user-input interrupts** — `clients/windows/src/hooks.rs`.
- **Windows planner prompt + safety rules (Win+L/Win+R/Alt+F4/Shift+Delete confirm, destructive shell deny)** — Python gate in `src/freefall/safety/` (shared), Windows-specific prompt rules in `src/freefall/brain/prompt.py`.
- **`freefall serve`/`mcp` over a loopback per-run token channel** — `src/freefall/server/` + owner-token tests (`tests/test_owner_token.py`).
- **`windows-latest` CI job** — `.github/workflows/ci.yml` runs macos/ubuntu/**windows** matrices.
- **README/CONTRIBUTING setup notes** — README ships Windows install docs; v0.3.0 (17 Dec 2026) releases a Windows MSI.

First-PR note in the issue (#41) is likewise merged.
