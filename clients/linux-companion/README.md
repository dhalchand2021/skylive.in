# Freefall for Omarchy (Hyprland + Quickshell + Rust)

An ultra-low-latency Linux Wayland companion for [Freefall](https://github.com/walidboulanouar/freefall), tailored for **Omarchy** desktops (**Hyprland** + **Quickshell** + **PipeWire**).

It pairs a zero-bloat Rust daemon (`clients/rust-agent`) with a Wayland layer-shell Quickshell UI (`clients/linux-companion`) that mirrors the macOS Freefall experience — click-through Drop pointer, Popover, 7-pane Settings, 7-step Onboarding, and an Omarchy Top Bar widget — while cutting end-to-end latency for local or remote OpenAI-compatible Vision LLMs.

---

## Highlights

- **macOS UI Parity on Wayland (`shell.qml`, `SettingsModal.qml`, `OnboardingModal.qml`)**
  - Click-through Canopy `DropShape` pointer with 60 Hz Hyprland IPC cursor tracking, spring follow, quadratic Bezier flight arc + 10-dot Canopy trail, landing click ripple, listening rings, thinking diagonal shimmer, error shake, live `SpeechBubble`, `LabelPill`, and `ConfirmPill`.
  - Stationary macOS-style `PopoverView`, full 7-pane Settings (`General`, `Models`, `Voice`, `Safety`, `Shortcuts`, `Privacy`, `About`), and 7-step Onboarding with live Wayland tool checks and a guaranteed `dry_run: true` test.
- **Native Omarchy Bar Widget (`omarchy-plugin/`)**
  - Drops directly into `~/.config/omarchy/plugins/freefall.companion` (EN / JA i18n included). Left-click toggles the Popover; right-click opens quick start/stop/settings controls.
- **Resolution-Independent Capture (1080p, 4K, 5K, 5K2K)**
  - Queries compositor monitor geometry dynamically and scales by vertical legibility (`540p` Fast / `720p` Normal, capped at `1920px` width) without distorting aspect ratio.
  - Supports **Private / Active-Window Crop** (`grim -g`) with automatic coordinate offset mapping, plus structured compositor window context injection.
- **Low-Latency Local & Cloud Pipeline**
  - **Speculative Vision Pre-warm**: captures and warms the VLM prefix cache while you are still speaking, cutting post-speech TTFT dramatically on prefix-caching servers.
  - **Zero-Disk Voice Capture**: streams PipeWire PCM (`pw-record`) directly in memory with RMS silence VAD auto-send (1.8 s silence in toggle mode) and posts WAV directly to any OpenAI-compatible `/v1/audio/transcriptions` endpoint.
  - **Instant OS Fast-Paths**: common actions (`scroll down/up`, `fullscreen`, `workspace N`) execute via compositor IPC / `/dev/uinput` in `< 5 ms` with zero LLM roundtrip.
  - **Pure-Rust `/dev/uinput` Live Mode**: zero external crates for click, double-click, right-click, and scroll, paired with `wtype` for typing and key chords.
- **Safety & Privacy First**
  - Defaults to **Dry-run** mode; every action passes through `safety.rs` (blocks destructive patterns and out-of-bounds coordinates).
  - Loopback-only HTTP daemon (`127.0.0.1:8769`), no CORS wildcard, native TLS via `curl` for `https://` endpoints, atomic `0600` config persistence at `$XDG_CONFIG_HOME/freefall/config.json`, write-only API key handling (`has_api_key` only in `/state`), and automatic key clearing on endpoint host change.

---

## Requirements

| Component | Package / Tool | Purpose |
| --- | --- | --- |
| Rust toolchain | `cargo` / `rustc` | Builds `clients/rust-agent` |
| Wayland UI | `quickshell` | Drop pointer overlay, Popover, Settings, Onboarding |
| Screen capture | `grim` | Full-screen and active-window Wayland screenshots |
| Microphone | `pw-record` (PipeWire) | In-memory 16 kHz mono PCM voice capture |
| HTTP / TLS | `curl` | `https://` TLS requests and launcher fast-path |
| Live text input *(optional)* | `wtype` | Typing and key chords in Live mode |
| Live pointer *(optional)* | `/dev/uinput` access | Native virtual mouse clicks & scroll in Live mode |
| Spoken replies *(optional)* | `espeak-ng` | Optional TTS when Voice replies are enabled |

---

## Quickstart

### 1. Build the Rust daemon

```bash
cd clients/rust-agent
cargo build --release
cd ../..
```

### 2. Link the launcher (optional, recommended)

From the repository root:

```bash
mkdir -p ~/.local/bin
ln -sf "$(pwd)/clients/linux-companion/freefall-companion" ~/.local/bin/freefall-companion
```

### 3. Install the Omarchy Top Bar widget (optional)

```bash
cp -r clients/linux-companion/omarchy-plugin ~/.config/omarchy/plugins/freefall.companion
```

Then enable **Freefall** in Omarchy's bar plugin settings (or restart the shell).

### 4. Start Freefall Companion

```bash
freefall-companion start
```

Manage the background user units anytime:

```bash
freefall-companion status
freefall-companion restart
freefall-companion stop
freefall-companion popover   # toggle the Popover
freefall-companion voice     # toggle voice listening
freefall-companion abort     # stop current task / clear overlay
```

---

## Recommended Hyprland Keybindings (Omarchy)

Add to `~/.config/hypr/bindings.lua` (adjust keys to match your keyboard):

```lua
-- Toggle Freefall voice listening (auto-sends on silence or second press)
bindd("CTRL", "Space", "Freefall voice", "exec", "freefall-companion voice")

-- Toggle Freefall Popover panel
bindd("SUPER SHIFT", "V", "Freefall popover", "exec", "freefall-companion popover")

-- Emergency stop / clear overlay
bindd("SUPER SHIFT", "Escape", "Freefall abort", "exec", "freefall-companion abort")
```

---

## Enabling `/dev/uinput` for Live Mode

Live mode uses a pure-Rust `/dev/uinput` virtual pointer. Ensure your user is in the `input` group and `/dev/uinput` is group-writable:

```bash
sudo usermod -aG input "$USER"
echo 'KERNEL=="uinput", MODE="0660", GROUP="input", OPTIONS+="static_node=uinput"' \
  | sudo tee /etc/udev/rules.d/99-uinput.rules
sudo udevadm control --reload-rules && sudo udevadm trigger
```

*(Log out and back in once for group membership to take effect.)*

---

## Configuration

All settings can be edited from the **Settings** or **Onboarding** modal and are persisted to:

```text
$XDG_CONFIG_HOME/freefall/config.json   (mode 0600)
```

Optional environment variable overrides (used as initial defaults before config is saved):

- `FREEFALL_LLM_URL` — OpenAI-compatible Vision base URL (default: `http://127.0.0.1:8000/v1`)
- `FREEFALL_MODEL` — Model name (default: `default`)
- `FREEFALL_API_KEY` — API key for remote endpoints (optional for local servers)
- `FREEFALL_STT_URL` — OpenAI-compatible STT base URL (e.g. local Whisper / speech.cpp server)
- `FREEFALL_STT_MODEL` — STT model name (default: `whisper-1`)
- `FREEFALL_COMPANION_ADDR` — Loopback bind address (default: `127.0.0.1:8769`)

---

## Vision Grounding & Latency Benchmark

A stdlib-only Python benchmark is included to measure cold/warm streaming TTFT, total latency, click-grounding accuracy across `720p` / `540p` / `432p`, and 2-way concurrent throughput against any OpenAI-compatible Vision server:

```bash
python3 clients/linux-companion/bench_skydive_gap.py \
  --base-url http://127.0.0.1:8000/v1
```
