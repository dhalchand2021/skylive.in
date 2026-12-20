# Issue #72 — Benchmark screen-to-click latency and task completion in the macOS app

- Upstream: https://github.com/walidboulanouar/freefall/issues/72
- Status: **triage**

## Verdict

Benchmark request for the Mac app path (screen-change to click through the
companion), to compare against Skydive. `freefall bench live` already exists
but exercises the headless client; an app-level variant needs macOS hardware
and the FixtureApp harness built for the app. Nothing here is broken - it is
a measurement feature, out of scope for this environment (no macOS
toolchain).

## Response draft

`freefall bench live` covers the headless path today; an app-level
screen-change-to-click run would be a nice companion benchmark but needs
someone on macOS to build and run it. Suggest filing it against the
contributor roadmap (#165) as a good first issue for a Mac contributor.
