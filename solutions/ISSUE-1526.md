# Issue #1526 — macOS: run Parakeet v3 with Core ML (Neural Engine) instead of ONNX on the CPU

- Upstream: https://github.com/walidboulanouar/freefall/issues/1526
- Status: **triage**

## Verdict

Feature request: run Parakeet v3 through Core ML on the Neural Engine
instead of ONNX Runtime CPU on Apple silicon. Real win for push-to-talk
latency, but it adds a Core ML conversion pipeline (model asset, converter
dependency, fallback) - roadmap; needs macOS hardware to benchmark.

## Response draft

ANE would cut transcription latency a lot - the CPU EP is the known
weak spot. Path: ship a converted Core ML asset (or convert once at
install), keep ONNX CPU as fallback, and bench both with the existing
voice tests. Needs a Mac contributor with an ANE machine; the packaging
question (asset size, licence) is the maintainer call.
