# Issue #379 — [Feature] Enable hands-free computer control with voice and gaze

- Upstream: https://github.com/walidboulanouar/freefall/issues/379
- Status: **triage**

## Verdict

Feature request combining voice + gaze (look at something, say what to do).
Eye tracking would need a new sensor input (macOS eye tracking or a camera
pipeline) and changes the privacy story; well outside the current
planner/safety design. Roadmap material, not a defect.

## Response draft

Fun direction, and it matches the roadmap's 'screen markup' family - but
gaze as an input channel is a product decision with real privacy
implications (a camera pipeline + what the model may infer). Suggest parking
it on roadmap issue #165; voice-only referring expressions already cover
some of the same ground via the accessibility tree.
