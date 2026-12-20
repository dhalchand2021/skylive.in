# Upstream #138: Save a finished task as a routine that replays without the model

https://github.com/walidboulanouar/freefall/issues/138 · Status: **already fixed on main**

---

**Evidence:** `src/freefall/server/routines.py` + `src/freefall/tasks/routines.py` + `tests/test_routines.py`, `tests/test_routine_steps.py`, `tests/test_routine_replay_asks_again.py`, `tests/test_routine_errors.py` — save, replay without model, safety re-asks. (Schedule/observe remain separate: #140/#141.)
