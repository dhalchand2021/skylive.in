# Solution — upstream #63: Windows and Linux: help wanted

Upstream: https://github.com/walidboulanouar/freefall/issues/63 · Repo: `walidboulanouar/freefall` · Status tracked in [`SOLUTIONS.md`](../SOLUTIONS.md)

---

**Solution sweep — issue analysis against current `main`.**

**Status: shipped — both clients exist; this umbrella issue can be closed.**

- **Windows client**: `clients/windows/` (UIA tree in `uia.rs`, per-window Windows.Graphics.Capture in `win/`, `SendInput` actions, hooks), distributed as an MSI since v0.2/v0.3.
- **Linux client**: `clients/linux/` (AT-SPI tree in `atspi.rs`/`ax.rs`, X11 + xdg-desktop-portal ScreenCast capture in `pixels.rs`/`monitor.rs`), distributed as an AppImage.
- Both speak the same protocol as the macOS client (`app/Sources/FreefallCore/Protocol.swift` ↔ `clients/protocol/`), fail closed when the target cannot be captured, never read password fields, and run every action through the same safety gate + Esc-twice stop + dry-run default.
- CI covers `windows-latest` and `ubuntu-latest` in `.github/workflows/ci.yml`; `clients/MONOREPO.md` documents how to contribute per-OS pieces.

Remaining OS-specific rough edges are tracked in dedicated issues (e.g. #2112, #2113, #1853, #1977, #1783).
