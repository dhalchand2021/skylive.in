# Issue #1528 — Feedback and Feature Suggestions for Freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/1528
- Status: **triage**

## Verdict

General feedback comparing Freefall unfavourably to Sky on speed,
fluidity and intelligence. No specific defect or repro; the actionable
parts (latency, planner quality) are the standing roadmap items covered by
BENCHMARKS.md and the decider/stream work.

## Response draft

Appreciate the honest comparison. The three levers that map to your
points: per-step latency (streaming + offline decider already cut most of
it - see BENCHMARKS.md), planner quality (provider/model choice, and the
speed-vs-quality trade the bench measures), and fewer visible stutters
(frame pacing). If one specific interaction feels worst, a screen recording
of it would let us target the next change.
