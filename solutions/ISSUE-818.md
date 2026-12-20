# Issue #818 — Compare first-click accuracy and latency on the same synthetic frames across planners

- Upstream: https://github.com/walidboulanouar/freefall/issues/818
- Status: **triage**

## Verdict

Feature: an opt-in planner benchmark on synthetic frames (first-action
accuracy vs a target rectangle, 8 positive + 4 absent/ambiguous cases,
no capture, no input). Nice fit with the existing `freefall bench`
family, but it is new work to design and land - roadmap/coordination, not a
defect.

## Response draft

This would slot neatly next to `freefall bench live`: same idea, offline
frames, scored against the target rectangle. Suggest proposing the fixture
format (frame + instruction + expected rect) on #165 first so other
benchmark PRs can share it; happy to review the harness when it lands.
