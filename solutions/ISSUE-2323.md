# Issue #2323 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2323
- Status: **triage**

## Verdict

RFC: an opt-in risk_confirm_on_failure = true setting that pauses for
confirmation when the configured risk decider is unavailable, instead of
the current offline fallback. Related discussion #1795. Default would stay
false (today's behaviour).

## Response draft

Feature request - needs a maintainer decision on the setting name and where it lives (trusted user config); the offline fallback path it would wrap is safety/gate.py's decider-error branch.
