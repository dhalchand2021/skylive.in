# Issue #1597 — macOS: fix Swift 6 concurrency warnings in Capture.swift and SpeechModel.swift

- Upstream: https://github.com/walidboulanouar/freefall/issues/1597
- Status: **needs platform**

## Verdict

Swift 6 concurrency/capture warnings in Capture.swift and SpeechModel.swift
under Apple Swift 6.4.2. Warning cleanup in the macOS app; needs a Swift
toolchain to compile and confirm silence - unavailable here.

## Response draft

Warning cleanups are welcome: mark the capture callback
`@Sendable`/isolate it properly and tighten the speech-model task handles
rather than silencing with `@preconcurrency`. Please attach the before/
after warning counts from a clean build so the PR can prove zero new
warnings.
