# Freefall Linux Desktop Client (PyQt6 / X11)

Desktop companion UI and X11 client for Freefall on Linux, speaking the `/v1/session` WebSocket protocol (`protocol/freefall-protocol.v1.json`).

## Features

- **Menu-bar / Tray Popover** (`popover_window.py`): frosted-glass 360 px command popover with text/voice input, live mic meter, mode switcher (`Dry-run`, `Background`, `Drive`, `Guide`), active task steps, and recent history.
- **Click-Through Drop Overlay** (`overlay_window.py`): 60 Hz transparent X11 overlay (`WindowTransparentForInput`) showing the animated Drop buddy, speech bubble, drawing annotations, and safety confirmation banner.
- **Onboarding, Settings & History** (`onboarding_window.py`, `settings_window.py`, `history_window.py`): provider/model setup with custom Base URL + live `/models` fetch, local STT (`parakeet:v3`, `canary:180m-flash`, `whisper:small`, `whisper:turbo`) and TTS (`edge:brian`, `kokoro:v1`, `system`) management.
- **X11 Native Backend** (`x11_native.py`, `state.py`): `mss` screen capture (`>BdI` binary frame header + `media.frame.meta`), `xdotool` mouse/keyboard control, `parec` / `sounddevice` 24 kHz audio streaming, and `Ctrl+Space` / double-`Esc` global hotkeys.

## Run

```bash
pip install PyQt6 mss Pillow websockets httpx numpy sounddevice
PYTHONPATH=clients/linux/desktop python -m freefall_app.main
```
