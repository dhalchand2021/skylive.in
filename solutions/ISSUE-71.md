# Issue #71 — Live mode: react sooner when a new target appears on screen

- Upstream: https://github.com/walidboulanouar/freefall/issues/71
- Status: **triage**

## Verdict

Frame-pacing proposal for Live mode: raise the active rate above the current
1 fps (Gemini Live) / 0.5 fps (OpenAI Realtime) when an action depends on a
control that appears after a previous step. The rates are deliberate backend
pacing choices in the brain's Live loop; changing them affects token cost and
server limits per session. This is a product-tuning item for the roadmap
rather than a defect: the current behaviour is 'works as designed, could be
smarter'.

## Response draft

Good observation - 'search, then open the second result' really does need a
faster re-frame after the first action. Suggest tracking it as a roadmap item
for Live pacing: e.g. a short burst of frames for N seconds after each
action, then back to the idle rate. The trade-off is per-frame token cost on
the vision backend, so it should stay opt-in or model-dependent.
