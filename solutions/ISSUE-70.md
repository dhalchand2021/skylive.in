# Issue #70 — macOS: let approved clicks run while the companion animates

- Upstream: https://github.com/walidboulanouar/freefall/issues/70
- Status: **triage**

## Verdict

Design proposal for the macOS app: dispatch a ready action while the companion
animation is still in flight instead of waiting for landing + 50 ms. The
timing figures (550-1,200 ms flight, ~0.60-1.25 s dispatch delay) come from
the reporter's measurement and are plausible, but the change lives entirely in
the Swift companion/execution scheduling (`app/Sources/`), where this
environment has no toolchain to build or measure it. The brain already hands
the action over as soon as the plan is approved; the wait is client-side
animation policy, so this is an app-behaviour decision for the maintainer,
not a brain bug.

## Response draft

Makes sense as an app-side latency win: dispatch on plan approval (or at
flight start) rather than landing + 50 ms, keeping the safety gate and dry-run
default untouched. Needs a maintainer decision on what the user sees when an
action fires before the companion settles; happy to adjust the animation
timing once someone with a Mac can measure both variants.
