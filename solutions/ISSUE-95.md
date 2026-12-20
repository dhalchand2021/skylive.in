# Solution — upstream #95: Planner repeats the same actions every turn until max_turns: no repeated-step guard

Upstream: https://github.com/walidboulanouar/freefall/issues/95 · Repo: `walidboulanouar/freefall` · Status tracked in [`SOLUTIONS.md`](../SOLUTIONS.md)

---

**Solution sweep — issue analysis against current `main`.**

**Status: fixed on current `main`.**

The planner loop now has the exact guard this issue proposed (`src/freefall/brain/loop.py`):

- Turn N repeats turn N−1's action lines verbatim → the lines still run (a second try can be legitimate), and the next turn's feedback says, in substance, *"you wrote exactly the same actions as last turn — they did not finish the task; do something different"* (`_repeat_blocked` / repeated-turn feedback).
- A second consecutive repeat (same lines three turns running) → the lines are **denied by the gate** (`gate.finalize(cmd, Verdict("deny", "repeated action"))`, printed `SKIPPED <line>: repeated`) and the run ends with the new status **`stuck`** naming the repeated lines — `RunResult.status` documents `stuck` in its docstring.
- The overlay message for `stuck` is privacy-safe: *"Stopped: the same actions kept repeating without progress"* (`failure_message` in `server/session.py`), never quoting typed text.

Net effect with `max_turns=6`: ~3 planner calls instead of 6, 2 posted clicks instead of 6, and a result that says *why* it stopped.
