# Upstream #131: Check the target before a send or submit, and check the evidence after

https://github.com/walidboulanouar/freefall/issues/131 · Status: **feature request (help-wanted enhancement) — not implemented on current main**

---

**Verdict:** Not implemented as described (no pre-send target re-check / post-send evidence check step). The gate checks risk and the model does early-done verification (`step_done`), but there is no dedicated confirm-after-submit primitive.

**Where a PR would start:** `brain/loop.py` after a send-class line: capture post-action frame, run the existing `step_done`-style decider check focused on the target's state, feed `evidence_mismatch` back to the planner; optional `gate` hint per line.
