# Try Parakeet v3 with Core ML

On an Apple silicon Mac running macOS 14 or later, you can opt into
`parakeet:coreml` for short push-to-talk requests. The encoder can use the
[CPU and Apple Neural Engine](https://developer.apple.com/documentation/coreml/mlcomputeunits/cpuandneuralengine).
Core ML chooses where to run each operation. The rest of the recognizer
runs on CPU. The default `parakeet:v3` selection stays on ONNX.

## Set up

1. [Prepare the pinned Core ML files](parakeet-coreml-models.md). Freefall
   reads an existing cache and verifies all 20 SHA-256 hashes. It never
   installs, updates or removes this copy.
2. This version of the Apple silicon app bundles a small helper. For a
   source install, use a native arm64 Python and Swift 6. Run `make venv`
   if needed, then `make parakeet-coreml` in the checkout. Set `VENV`
   to the brain's virtual environment if it differs from `.venv`.
3. Keep the standard `parakeet:v3` model installed for local fallback.
   In a source checkout this needs Python 3.12 or 3.13 and `.[local-stt]`.
   The native helper itself doesn't need the Python ONNX runtime.

For an app using the default FluidAudio cache, open **Settings > Voice >
Understand speech with** and select **Parakeet v3 (Core ML) · Experimental**.
A new choice appears only after the helper and files pass the status check.
A previous selection is kept even if its files go missing. To switch back,
pick the regular Parakeet v3 model.

For a different model folder, set `FREEFALL_PARAKEET_COREML_DIR` in the
environment of the process launching Freefall. For example, in the same
shell as the separate cache setup, use the following source commands.

```sh
export FREEFALL_PARAKEET_COREML_DIR="$models"
.venv/bin/freefall speech-model status
.venv/bin/freefall doctor --stt parakeet:coreml
.venv/bin/freefall serve --stt parakeet:coreml
```

`status` prints `parakeet:coreml ready` for verified files and an executable
helper. `doctor` reports missing files even if the local fallback is ready.
Neither runs inference. You can also set `FREEFALL_STT=parakeet:coreml`
for a manually launched brain. An explicit `--stt` argument takes precedence.

## What to expect

- The brain starts and primes one helper, then reuses it. The first request
  may wait for Core ML to specialize the encoder. Model memory stays
  allocated until a switch or shutdown. Decoder state resets per recording.
- The native path accepts 0.1 to 15 seconds of 24 kHz mono PCM16, the Mac
  client's format. Longer recordings and other rates (including some
  `--voice-file` inputs) go to local ONNX in full. The next supported
  command can still use the helper. Both models can remain in memory.
- If the helper is unavailable, fails or times out, Freefall tries the
  entire recording with the installed local `parakeet:v3`. After a helper
  failure, switch models or restart the brain to retry Core ML. An
  automatic fallback to another downloaded model such as Canary keeps
  the helper disabled. With no usable local model the CLI reports an
  error. Push to talk retains the app's existing on-device fallback options.
- Audio stays local and Live mode stays off. The resulting text still goes
  to the configured planner. Transcripts may differ from ONNX. Check
  names and short commands before relying on them.
