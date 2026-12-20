# Check long task context and interruption boundaries

Run locally from an installed development checkout.

```sh
python scripts/bench_sessions.py
python scripts/bench_sessions.py --emit-demo > checkpoints.jsonl
python scripts/bench_sessions.py --replay checkpoints.jsonl
```

Two measurements are kept separate.

**Prompt visibility.** The default run writes synthetic facts to a new
in-memory TaskStore and builds the real planner context at each turn. It
tracks when the first fact leaves the prompt, whether it is still stored,
whether the active request is retained, and the UTF-8 size of each context.
An interleaved task has its own notes. Prompt size is not a token count.
Dropping a note from a bounded context is an observation, not proof of a
memory bug or loss of stored data.

**Checkpoint replay.** Each flow has two interruption cases, just before
or just after an edit was acknowledged. Each pair shares a history of 5,
15 or 30 note writes from the prompt probe (24 controls in all). In
`--emit-demo`, `completed` includes a `note-<id>` step for each note
read back from that task's store, including notes no longer in the prompt.
Notes belonging to the other task are excluded. Acknowledging a saved
step again on resume counts as a duplicate. The `writes` field counts
edits to the target. Saving notes in the task store leaves it unchanged.

The demo assigns 100 ms per event **after** interruption. Before the edit
acknowledgement there are three events left (acknowledge the edit, confirm
and acknowledge finish), or 300 ms. After it there are two, or 200 ms.
These values are the same at all three history lengths. They exclude
prompt construction and earlier turns. No routine is executed or resumed.
For measurements supply normalized fixture observations in JSONL, using
the demo as an example. Do not share real session logs.

- Give every trace a unique id. Match the session, task and target in
  `binding` against the corresponding observed `resumed` binding.
- Freeze the completed and remaining step IDs at interruption. A repeated
  acknowledgement or an incorrect remaining sequence fails even if the
  final state looks right.
- Label every new confirmation and acknowledgement with the current
  epoch. An older confirmation cannot authorize a new step. These are
  observations only. No permission is granted by the checker.
- Provide independent expected and observed states. A missing readback is
  unverified. The tool checks the specified event budget up to 40 events.
  When a deadline_ms is given, supply the actual elapsed_ms too.
- The summary counts errors by type. The default control timings are
  simulated. A recorded replay omits simulated prompt observations.

Exit 0 means all checkpoint controls or observations passed. Exit 1
indicates a failed observation. Invalid input exits 2.
