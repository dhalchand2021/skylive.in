# Task-failure prediction: feasibility

This experiment assesses whether Freefall's committed planner benchmark can
support task-failure prediction. It does not train or ship a classifier.

## Run the report

From the repository root:

```sh
python scripts/bench_failure_prediction.py
python scripts/bench_failure_prediction.py --format json
python scripts/bench_failure_prediction.py --input path/to/benchmark.json
```

The tool uses only the Python standard library and reads the committed
`benchmarks/models/partial.json` by default. It does not read a user's local
`runs/` directory, inspect screen content, transmit telemetry or change
Freefall's runtime behavior.

## Why it does not train a model

The current planner benchmark contains repeated trials of a small set of
fixed task fixtures. Repeated trials estimate variability for those fixtures;
they do not create new independent task scenarios. A random row split would
put repetitions of the same task in both training and test sets and would
overstate generalization.

The current records also lack step-level or in-flight execution signals.
Fields such as task duration, cost, safety verdicts, confirmation outcomes
and final file state are measured or labelled after execution. They are
reported as excluded fields, not used as predictors.

The task identifier is a fixture identifier, not a reusable description of
task intent or complexity. The planner provider is available before execution,
but provider alone is not a sufficient feature set for a useful failure model.

## Next data needed

Before training a model, agree on a privacy-reviewed, offline data contract
with the maintainers. It should define:

- A task-level outcome label and a stable run identifier.
- Task categories or complexity labels defined before execution.
- In-flight signals with precise timestamps, such as planner retry counts,
  rejected actions and progress checkpoints, if those signals are already
  recorded and safe to retain.
- Explicit rules excluding prompts, typed text, screenshots, credentials,
  file contents and other personal data.
- A task-grouped evaluation protocol that holds out complete task scenarios.

Start with a simple baseline. Report precision, recall, F1 and calibration
only after there are enough independent task scenarios to make a held-out
evaluation meaningful. Do not let a prediction affect the safety gate or
action execution as part of this experiment.

## Interpretation

The report is a data-readiness check, not evidence that Freefall can or
cannot be predicted in general. It describes only the committed benchmark
fixture and should be rerun when maintainers approve a larger, suitable
dataset.
