# Issue #1679 — lagging

- Upstream: https://github.com/walidboulanouar/freefall/issues/1679
- Status: **triage**

## Verdict

Vague performance complaint ('the model is lagging') with no environment,
provider/model, or which step lags (transcription, planning, first click).

## Response draft

Lag has four distinct sources and the fix differs for each: speech
transcription (local vs cloud STT), planner first token (provider/model -
see BENCHMARKS.md for measured numbers), frame capture/transfer, or the
click round-trip. Which one feels slow, on which provider, with an example
request? That narrows it immediately.
