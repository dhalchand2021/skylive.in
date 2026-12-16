# Freefall Companion for Linux (Wayland / Quickshell + Rust)

Model-agnostic Linux desktop companion and Rust GUI agent for Freefall.

## Features
- **Click-through Drop pointer (`shell.qml`)**: Canopy Drop silhouette with spring follow, quadratic Bezier flight arc + trailing dots, landing click ripple, listening rings, thinking shimmer, error shake, live `SpeechBubble`, and `LabelPill`.
- **Stationary macOS-style Popover, 7-Pane Settings & 7-Step Onboarding**: Full OpenAI-compatible Vision & STT endpoint configuration (`http://` or `https://` with TLS), persisted in `$XDG_CONFIG_HOME/freefall/config.json` (`0600`), with explicit privacy consent gating and API key write-only storage.
- **Resolution-independent capture**: Dynamically queries monitor geometry and scales by vertical legibility (`540p` Fast / `720p` Normal) preserving aspect ratio across 1080p, 4K, 5K, and 5K2K ultrawides, plus Private / Active-Window crop (`grim -g`).
- **Low-latency local pipeline**: Speculative Vision pre-warm during speech, zero-disk in-memory PipeWire PCM audio pipe with silence VAD, instant OS-native fast-path commands, and native Linux `/dev/uinput` virtual pointer execution for Live mode.

## Quickstart
```bash
# 1. Build the Rust companion daemon
cd clients/rust-agent
cargo build --release

# 2. Launch Freefall Companion (requires quickshell, grim, pw-record, curl; optional wtype)
../linux-companion/freefall-companion start
```

Environment overrides (all optional):
- `FREEFALL_LLM_URL` (default `http://127.0.0.1:8000/v1`)
- `FREEFALL_MODEL` (default `default`)
- `FREEFALL_STT_URL` (OpenAI-compatible `/v1/audio/transcriptions` base URL)
- `FREEFALL_STT_MODEL` (default `whisper-1`)
- `FREEFALL_COMPANION_ADDR` (default `127.0.0.1:8769`)
