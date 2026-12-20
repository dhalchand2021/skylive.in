# Issue #1981 — Background can report “nothing ran” after an acknowledged action, and count refusals across a wait

- Upstream: https://github.com/walidboulanouar/freefall/issues/1981
- Status: **fixed on this branch**

## Verdict

Confirmed: the refused-stuck stop message claimed 'so nothing ran'
even when earlier lines had reached the client (the reporter's click was
acknowledged before three refused shortcut turns), which made repeating
the completed work look safe. `result.commands` turned out to count
planned lines including refused ones, so it could not be used for the
claim.

Fixed on this branch (commit `5aa7f90`): RunResult gains `lines_ran` -
action lines that passed the gates (refused lines never reach
`_repeats`) - and both the loop reason and the session's stop text say
'N earlier line(s) ran - look at the screen before repeating' when any
did, keeping the original wording when none did. Test:
`tests/test_refused_turns_stop_1226.py::test_a_stop_after_real_work_says_earlier_lines_ran`.

## Response draft

Fixed: the stop message now counts the lines that actually reached the
client and tells you to check the screen before repeating, instead of
claiming nothing ran while your click sat in Notepad. The counting is
deliberately gates-passed, not client-acked - refused lines never
increment it. The wait-vs-click streak semantics you tabulated were left
as they are (waits neither reset nor advance the streak); if you want
waits to count as progress, that is a separate design call - happy to
hear the argument.
