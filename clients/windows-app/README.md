# Freefall for Windows: the desktop app

`freefall.exe` is the native Windows desktop app: a tray app with a WebView2
popover (onboarding, settings, command box, task steps, history), a floating
confirmation card, a global push-to-talk shortcut with microphone capture,
agent voice playback, spoken replies, and a transparent click-through overlay
for the companion pointer and the brain's drawings.

It is the Windows counterpart of the macOS app, built on the shared Rust
client (`clients/core`) and the real Windows backends (`clients/windows`). The
brain is the Python `serve` process this app starts with a fresh owner token.

## What it does

- **Tray icon and single instance.** Closing the window keeps Freefall in the
  tray; a second launch shows the running window. The tray menu has Open,
  Stop and Quit.
- **Onboarding.** Pick a model (OpenRouter, OpenAI, Anthropic, Gemini,
  DeepSeek, Local Ollama or the offline Demo), enter the key once (stored in
  the Windows Credential Manager, never in a file), read what leaves the
  computer and agree.
- **Push to talk.** Hold **Ctrl+Alt+Space** (configurable in Settings; Ctrl+
  Space is the input-method switch on Chinese Windows) and speak. The default
  chord is a low-level keyboard hook that never swallows input. Releasing
  sends `input.audio.end` with the pointer position, so a spoken "click"
  lands where you point.
- **Live voice.** The Live button streams the microphone to the brain's Live
  model and plays `voice_out` audio back; transcripts show above the task.
- **Modes.** Dry-run, Background (Private/one app), Drive (after explicit
  consent) and Guide, with the same mode gates as the other clients.
- **Confirmation card.** A confirmation from the brain appears as a floating
  always-on-top card with a countdown; nothing approves itself, a timeout is
  a denial, and the main window shows the same card as a fallback.
- **Consent.** The first request to a new hosted service shows the recipient
  list and asks before any frame is sent; accepted sets are kept in
  `~/.freefall/client-consent.json` (the same file the CLI uses).
- **Overlay / drawings.** `point`, `circle`, `arrow`, `highlight`, `clear`
  command lines and `ink.draw` events are drawn on a transparent,
  click-through, capture-excluded overlay covering the primary monitor.
- **Spoken replies.** `say` lines are read aloud by the built-in Windows
  voice (SAPI `SpVoice`) when "Speak replies aloud" is on.
- **Brain lifecycle.** The app starts its own brain with an owner token (the
  handshake is required for Drive consent, Live and confirmations), passes
  only the keys saved in the Credential Manager, and stops the brain on exit.
  A brain started by hand (`FREEFALL_BRAIN_URL`) is used unverified.

## Layout

```
clients/windows-app/
  src/main.rs      UI event loop, tray/hotkey/session wiring, settings IPC,
                   confirm and overlay windows
  src/session.rs   worker thread: core Client + Windows backends, frames,
                   confirmations, audio framing, draw events, app list
  src/audio.rs     cpal WASAPI microphone (24 kHz PCM16 mono, 20 ms chunks)
                   and voice_out playback
  src/hotkey.rs    global push-to-talk low-level keyboard hook
  src/tray.rs      notification-area icon, menu, hidden window, single instance
  src/tts.rs       SAPI spoken replies
  src/brain.rs     brain launcher (bundled Python or .venv, owner token, keys)
  src/settings.rs  settings.json, provider catalog, Credential Manager keys
  ui/index.html    the popover (state-driven, no bundler)
  ui/confirm.html  the floating confirmation card
  ui/overlay.html  the transparent drawing overlay
  build.rs         copies WebView2Loader.dll next to the built executable
```

## Development

Prerequisites: Rust (the pinned toolchain, `rust-version = 1.85`), the MSVC
or `x86_64-pc-windows-gnullvm` target with `llvm-mingw` for the latter, and
a Python 3.11+ brain in this checkout (`uv venv --python 3.12 .venv` then
`uv pip install -e ".[dev]"`).

```powershell
cargo run --manifest-path clients/Cargo.toml -p freefall-app
cargo test --manifest-path clients/Cargo.toml -p freefall-app
```

The app finds the brain in this order: `FREEFALL_PYTHON`; the bundled
`brain\python\python.exe` one folder above `bin\freefall.exe` (installed
layout); then `.venv\Scripts\python.exe` walking up from the executable or
the current folder. `FREEFALL_BRAIN_URL=ws://127.0.0.1:8799/v1/session`
connects to a brain someone else started (unverified; used for tests with a
mock brain). `FREEFALL_OVERLAY_CAPTURABLE=1` keeps the overlay in screen
captures for debugging.

The WebView2 runtime is part of Windows 11 and Edge; `wry` links
`WebView2Loader.dll` dynamically and `build.rs` copies it next to the
executable. `--minimized` starts hidden in the tray (what "Start Freefall
when I sign in" registers under `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`).

## Packaging

- `clients/windows/packaging/build-msi.ps1` builds `freefall-windows.exe`,
  `freefall.exe`, `WebView2Loader.dll` and the icon into the MSI's `bin\`;
  the Start menu entry runs `freefall.exe`. The MSI check
  (`scripts/ci/check_msi.py`) requires those files.
- `clients/windows-app/packaging/build-portable.ps1` stages a portable
  folder (no installer) for local testing: both executables, the WebView2
  loader, the icon, and `libunwind.dll`/`libwinpthread-1.dll` when the
  gnullvm/llvm-mingw toolchain is on PATH.

Settings live in `%APPDATA%\Freefall\settings.json`; keys live in the
Credential Manager under `Freefall:<ENV_NAME>` (for example
`Freefall:OPENAI_API_KEY`). The consent file is `%USERPROFILE%\.freefall\client-consent.json`.
