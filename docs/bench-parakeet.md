# Compare Parakeet on Apple silicon

How much time does a user wait for a transcript after releasing push to
talk? This offline benchmark sends the same seven [synthetic WAVs](../tests/fixtures/voice-bench)
to Freefall's CPU recognizer and a Swift Core ML helper. It uses the same
24 kHz conversion and speech-end detector as `bench-speed`. It does not run
a microphone, planner, app, action, speech server or download.

## Run

1. Use macOS 14 or later, arm64 Python 3.12 or 3.13 and Swift 6
   (`xcrun swiftc --version`). From a source checkout, run `make venv`.
2. [Prepare the Core ML cache](parakeet-coreml-models.md). For the default
   directory, omit `--coreml-dir` below.
3. For the CPU comparison, install the optional dependencies with
   `uv pip install --python .venv/bin/python -e '.[local-stt]'` and use a
   previously installed `parakeet:v3`. The command checks the exact hashes
   in [local_speech.py](../src/freefall/audio/local_speech.py). If the
   pinned download is unavailable, `--coreml-only` runs all four native
   modes without the ONNX files or runtime.

```sh
make bench-parakeet ARGS="--runs 4 --output .scratch/parakeet.json"
# With the separate cache from the setup instructions and no ONNX baseline
make bench-parakeet ARGS="--coreml-only --coreml-dir '$models' --runs 4"
```

`FREEFALL_MODELS_DIR` can point to the parent of an existing
`parakeet-tdt-0.6b-v3-int8` folder. Verification happens before timing.
The optimized helper builds in a temporary directory. The JSON contains
the chip, OS, Python version, model identifiers, PCM hashes, timings and
fixture transcripts. Please include the report, Swift version, power mode
and any competing load when comparing machines.

## Read the results

All paths receive the complete, untrimmed recording at simulated release.
Only setup overlaps recording. Fixture order is seeded per repetition and
mode order reverses every other repetition.

| Mode | Work before release |
| --- | --- |
| `onnx` | Keep one Freefall `parakeet:v3` model warm, using its normal CPU thread limit. |
| `release` | None. Launch a new Core ML process at release. |
| `first-packet` | Start loading a fresh helper after the first 40 ms of audio. |
| `primed` | As above, plus a dummy encoder prediction before reading audio. |
| `reuse` | Warm a single helper on `scroll.wav` before each batch and reset decoder state per request. |

- **First load through text** times model creation through the first
  `scroll.wav` transcript separately. Either backend returning blank text
  for this voiced clip stops the run. File caches and Core ML compilation
  caches may already be warm. This is one observation per backend.
- **Release** is elapsed time from simulated release through text, including
  shutdown for a fresh helper. **Speech** also includes trailing silence
  after the last 20 ms frame above −40 dBFS. Both show interpolated p50/p95
  in milliseconds. These clocks end before planning or UI feedback.
- **CPU** is mean process CPU time per request, including overlapping setup
  for new processes. The parent and helper are both counted. Shared
  warmups are excluded. CPU time does not measure energy.
- **RSS** and **neural** are separate process lifetime peaks in MiB.
  RSS uses the Python process for ONNX and the child for Core ML.
  Peaks can include warmup, have different accounting scopes and should
  not be summed. A dash means the counter was unavailable.
- **Different** counts exact string mismatches against ONNX (or `reuse`
  for `--coreml-only`), including punctuation. Inspect the JSON before
  drawing conclusions about quality. Repetitions of seven synthetic
  English commands cannot establish an error rate across languages.

The Swift path uses the stock `Encoder_v2` with
[`.cpuAndNeuralEngine`](https://developer.apple.com/documentation/coreml/mlcomputeunits/cpuandneuralengine)
and runs preprocessing, the decoder and joint network on CPU. To check
device placement separately, record the helper in Instruments using the
Core ML template and inspect Neural Engine hardware intervals for encoder
predictions. The compute setting and memory counters alone cannot confirm
hardware execution.
