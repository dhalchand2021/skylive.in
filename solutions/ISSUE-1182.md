# Issue #1182 — macOS headless Live can show Listening when the client has no microphone input

- Upstream: https://github.com/walidboulanouar/freefall/issues/1182
- Status: **triage**

## Verdict

Claimed-by-reporter macOS issue: headless Live can show 'Listening' when the
client has no microphone input. The reporter asks the maintainer to confirm
intended headless behaviour before patching, and offers the wording plus
offline regression tests. Coordination thread - no code change can be
verified here (macOS).

## Response draft

No conflicting work is in flight that we know of - please go ahead with
the patch and the offline tests. Worth stating the intended contract in the
PR: headless Live with no input device should say 'no microphone' rather
than 'Listening', and the indicator should track actual audio frames (same
family as #1156).
