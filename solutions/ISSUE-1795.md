# Issue #1795 — Proposal: remove the separate decider model from the default loop

- Upstream: https://github.com/walidboulanouar/freefall/issues/1795
- Status: **triage**

## Verdict

Design proposal: remove the separate decider model from the default loop
(planner does the bounded judgments, deterministic rules where possible,
second model only as opt-in fallback). A real architecture direction with
latency/cost upside and quality risk - maintainer decision, and the
existing benches are the measurement that would justify it.

## Response draft

The latency case is strong (the decider is a whole extra round trip per
judgment), and the offline `local` decider already covers the deterministic
half. Suggest an experiment first: bench A/B on the everyday suite with
the decider defaulted to `local` and the structured planner judgments on -
if accuracy holds, the default flips; if not, the numbers say where the
second model is still needed.
