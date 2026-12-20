# Issue #2298 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2298
- Status: **fixed on this fork**

## Verdict

Both mechanisms the reporter measured are real and both are fixed, taking
their candidate fixes 1 + 2:

- **Two baselines** (capture/gate.py): `last_thumb` still feeds the keep
  decision exactly as before (same frames kept, same bandwidth), while
  `changed` reads a new `changed_thumb` that only moves when the answer
  was yes. A heartbeat keep can no longer make slow change invisible: the
  reporter's progress-bar repro (1 % steps, shipped 2 s heartbeat) now
  crosses the threshold again instead of only ever reporting the first
  frame.
- **Worst tile, not the frame mean**: `changed` takes the largest tile mean
  over a 6x4 grid of the 96x60 thumbnail (16x15 px tiles, BOX downscale),
  so the reporter's 120x32 button - 0.310 on the whole-frame mean, far
  under 1.5 - now clears the threshold, while the keep path and the frame's
  `diff` are untouched. The 16x16 checkbox (0.034 mean, ~0.8 worst tile)
  still sits under it, which is the part the reporter expected tiling to
  fix only partly.

Signature, consumers and docstring contract are unchanged: `check()` still
returns `(keep, changed, score)`, and `_settle`, `_replan_watch`,
`_moved_since_mutation` and `resolve` keep reading the same flag. Tests in
tests/test_safety_tasks_capture.py: the heartbeat can no longer hide slow
change, and a button-sized change counts only because of the tiles (the
test asserts the frame mean alone would have missed it).

## Response draft

Both picks are in: changed now has its own baseline that only moves on a real change (heartbeat keeps cannot swallow slow drift) and is scored as the worst 6x4 tile of the thumbnail, so your 120x32 button registers while the keep decision, bandwidth and all four consumers stay exactly as they were. The checkbox is still under the tile threshold, as your analysis predicted - that is the remaining gap, and the floor path is what catches it today.
