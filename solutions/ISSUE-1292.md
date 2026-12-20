# Issue #1292 — Windows launcher: set /p splits task lines longer than 1023 characters

- Upstream: https://github.com/walidboulanouar/freefall/issues/1292
- Status: **fixed on this branch**

## Verdict

Correct diagnosis: `set /p` in the launcher's `:ask` returns at most 1023
characters per Enter, so a longer instruction is split and the remainder is
read as the next task - several `--text` calls instead of one. The report is
explicit that this predates #1066 and was found while reviewing #1061.

Fixed on this branch together with #1061 (same launcher batch): `:ask` no
longer uses `set /p` at all. The bundled Python reads the console line
(`sys.stdin.readline()` - no cmd 1023-char cap) and runs the client with the
task as a proper argv element. `tests/test_freefall_cmd.py` feeds a
5,000-character line through the launcher's exact `-c` one-liner and asserts
the fake client receives it unchanged; the structural test asserts
`set /p "TASK=` is gone from the launcher.

## Response draft

Fixed alongside #1061: the launcher reads each task with the bundled Python
instead of `set /p`, so long instructions arrive as one `--text` (tested
with a 5,000-character line). Your review note was right that it's
pre-existing - thanks for the precise characterisation; the regression test
now pins the behaviour.
