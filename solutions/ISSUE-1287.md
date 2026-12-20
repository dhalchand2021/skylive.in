# Issue #1287 — Explore a fine-tuned decision model for speed

- Upstream: https://github.com/walidboulanouar/freefall/issues/1287
- Status: **triage**

## Verdict

Discussion: fine-tune an open-source decision model to approach Skydive's
latency. Research/experiment direction - the repo's current speed levers
are the offline decider, prompt size, and streaming; a fine-tune needs a
dataset (the bench suites could generate one) and training infra this
project doesn't have.

## Response draft

Plausible path: the existing benches already score first-action accuracy,
so a dataset of (frame, instruction, correct action) could be collected
from successful runs and used to fine-tune a small VLM. Before committing
to training, worth measuring where the current gap actually is - offline
decider + smaller planner models already close most of it (see the
benchmarks in BENCHMARKS.md). Happy to sketch the data-collection format if
someone wants to try.
