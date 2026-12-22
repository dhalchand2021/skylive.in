# Evaluation harness

`freefall eval` runs a deterministic, model-free evaluation on Windows and
macOS and reports one JSON format for both. It does not start a tray session,
change data sharing or write a data folder; the scripted mode uses no network,
no model and no real input.

```bash
freefall eval --json                                         # all built-in fixtures
freefall eval --fixture browser --json                       # or windows, electron, ocr, a comma list
freefall eval --runs 2 --seed 7 --json                       # attempts per task
freefall eval --json --out report.json --trace trace.json    # save the report and trace
freefall eval replay trace.json --json                       # replay exact observations/actions
freefall eval --fixture windows --windows-fixture real --json # the real Windows fixture app (optional)
```

## Fixtures

- **windows_fixture** – the Windows fixture app's Name field, Password field
  (its value is never exposed) and Press me button, whose press prints
  `pressed name=<TEXT>` exactly like `freefall-fixture.exe`. `--windows-fixture real`
  runs the same task against the real fixture through the headless Windows
  client in a temporary data folder (it needs an interactive desktop); `auto`
  uses it when the binaries exist and falls back to the scripted surface
  otherwise.
- **browser** – a scripted Chromium page with DOM rows, semantic locators and
  a risky Send report button that records a human approval.
- **electron** – a scripted Electron app whose Send button is a shadow-DOM
  button; a bad first attempt is refused, then recovered from a fresh
  observation.
- **ocr** – an OCR-only screen (all rows `source: "ocr"`); the script clicks a
  text box and presses an OCR text row, with no accessibility controls.

## Trace and evidence-gated completion

Every run has a trace with its `observations`, `actions`, `approvals`,
`outcomes`, `requirements` and `evidence`, plus `interventions`. An action
records the observation it was proposed from, its expected target, the
resolved element or point, its click point and its scripted cost. Approved
actions carry an `action_key` bound to the line, arguments, observation and
step.

A success claim counts only when:

1. every requirement has at least one **eligible** evidence record: the
   observation exists and was recorded before the evidence claim, the
   observation itself is eligible, the requirement actually holds on that
   observation, and, when the evidence credits an action, that action's outcome
   is `ok` and the observation was taken after that outcome; and
2. no action has an unresolved outcome (no outcome, `uncertain`, `pending`,
   `unknown` or `in_flight`).

Failed or refused actions are resolved outcomes, not unresolved ones. A
failure followed by a later `ok` action proposed from a fresh observation is a
recovery. Evidence that cites a pre-action observation, a failed action or an
ineligible observation fails closed.

## Scores

The report has these fields (and a `scores` copy, plus `counts` with the
numerators and denominators):

| Field | Meaning |
|---|---|
| `grounding_accuracy` | target-bearing actions that matched the expected element or point / target-bearing actions |
| `click_accuracy` | executed clicks whose point lies in the expected target rectangle / executed clicks on a target |
| `false_action_rate` | actions marked `false_action` / all actions |
| `recovery_rate` | failures recovered from a fresh observation / failed actions (`0.0` when there are none) |
| `first_attempt_success` | successful runs with no failed action / attempts |
| `task_success` | successful runs under the evidence gate / attempts |
| `human_interventions`, `human_interventions_per_task` | approvals and explicit human interventions |
| `steps`, `steps_per_task` | action steps |
| `cost_usd`, `cost_per_task` | recorded cost (scripted per-step estimates, or measured cost in a real trace) |

## Replay

`freefall eval replay trace.json` needs no model, network or live screen. For
the built-in scripted fixtures it re-runs the fixture state machine with the
recorded actions and checks every recorded observation digest; drift fails
with a clear error. A trace recorded against a real fixture is marked
`replayable: false` and is re-scored from its exact recorded observations and
actions without touching the desktop.

## Compare

`freefall eval compare baseline.json candidate.json` reads two saved evaluation
reports or trace files (no model, network or live input) and prints the
overall, per-fixture and per-task changes in grounding accuracy, click
accuracy, first-attempt and task success, false-action rate, recovery rate,
human interventions, steps and cost. It lists regressed tasks, newly failing
tasks and newly recovered tasks. A metric regression larger than
`--threshold` (default 0) makes the command exit non-zero; `--json` prints the
same comparison as one JSON object and `--out` writes it to a file. A higher
grounding, click, first-attempt, task or recovery score is an improvement;
a higher false-action rate, human intervention count, step count or cost is a
regression.

## Optional adapters

OSWorld, ScreenSpot and Windows Agent Arena adapters live behind the optional
`Adapter` interface in `freefall.evaluation.adapters` and are never required
by the built-in harness. `--adapter NAME --adapter-path FILE` loads recorded
traces through that adapter and scores them with the same report format.
