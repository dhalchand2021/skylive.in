# Issue #1238 — Support for Intel Macs (macOS x86_64) + Developer Help Wanted

- Upstream: https://github.com/walidboulanouar/freefall/issues/1238
- Status: **triage**

## Verdict

Help-wanted feature request: Intel Mac (x86_64) builds - the official
macOS release is Apple-silicon only while Windows/Linux ship x86_64.
Packaging/CI work (universal binary or separate artifact) plus whatever
Swift/perf assumptions exist; needs macOS + an Intel machine to verify.

## Response draft

A universal (or separate x86_64) DMG is mostly a release-pipeline change:
build the app for both architectures, watch the bundler's Python arch, and
smoke-test on an Intel Mac. If you have one, the highest-value first step
is `arch -x86_64 make app-stable` from source and a note of what breaks -
that tells us whether any code assumes arm64.
