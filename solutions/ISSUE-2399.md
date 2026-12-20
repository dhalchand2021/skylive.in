# Issue #2399 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2399
- Status: **fixed on this fork**

## Verdict

The brain treated an app-side rejection as the end of the task: `uia`
("act: 0x80131509 ...") and `bad_command` fell through to the killswitch
with the opaque "command failed or denied" stop, and `stale_target` waited
5 s for a fresh frame and then stopped with "no fresh frame" - no feedback
to the planner, no re-observation, and on Firefox (heavy frames) the
element list was often stale again immediately, so the task died on a hard
error instead of routing around it.

Fixed in src/freefall/server/dispatch.py:

- `RECOVERY_HINTS` gains `uia` and `bad_command`: like `no_target_app` and
  `background_focus`, they now cost a bounded recovery (feedback line plus
  what to do instead - re-read this turn's list, or fall back to
  coordinates - and `MAX_RECOVERIES` attempts before the stop).
- `stale_target` no longer jumps straight to the killswitch: it waits for
  a fresh frame, feeds back "the app changed; use the next turn's element
  list" (or, when the screen never redraws, "click by coordinates, or wait
  for the app to redraw"), and counts toward the same `MAX_RECOVERIES`
  budget, so a stubborn loop still stops.

The interrupt semantics are unchanged - the rest of a turn with a known
stale target still does not run - and Drive mode still fails closed (hints
only apply in Background and dry-run, as before).

Tests in tests/test_background_recovery.py: a `uia` and a `bad_command`
refusal reach the planner with their hint and the task completes; a stale
click with a fresh frame continues with the new list; `MAX_RECOVERIES`
stale clicks in a row still stop the task.

## Response draft

Fixed: stale, uia and bad_command refusals are now bounded recoveries - the planner gets a hint (re-read the list, or use coordinates) and the task goes on, and only a recovery budget that runs out, or a screen that never redraws, stops it. Drive still fails closed. Please try the Firefox flow again on the next build.
