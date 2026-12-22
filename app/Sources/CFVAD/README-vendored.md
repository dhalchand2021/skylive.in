# CFVAD: libfvad (WebRTC Voice Activity Detection)

Vendored C source files from upstream `libfvad` (WebRTC VAD standalone port by Daniel Pirch, the 13 core `.c` files under `src/`; `tests/` and `examples/` are omitted).

- **License:** BSD-3-Clause (The WebRTC project authors & Daniel Pirch). See `LICENSE`, `AUTHORS`, and `PATENTS` in this directory.
- **Usage:** `fvad_new()` -> `fvad_set_mode(_, 2)` (Aggressive) -> `fvad_set_sample_rate(_, 16000)` -> `fvad_process(...)` per 20 ms frame (320 samples).
