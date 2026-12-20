# Issue #1226 — KeyError: 'cmd_id' kills every task on Windows with the gemini provider (0.2.0)

- Upstream: https://github.com/walidboulanouar/freefall/issues/1226
- Status: **triage**

## Verdict

Windows + gemini: every command-producing task dies with
`KeyError: 'cmd_id'` on 0.2.0 while plain questions work. On current main
there is no `'cmd_id'` key read left in the brain (`grep` over src finds
only writes/`.get` in server/dispatch.py and server/session.py), and the
command path was reworked after 0.2.0 - the raise site no longer exists in
this tree. Cannot confirm the fix without the reporter's stack trace or a
gemini Windows repro; needs-repro on main.

## Response draft

The `KeyError: 'cmd_id'` raise site isn't in current main - the command
dispatch path was reworked after 0.2.0 (only writes and .get() reads
remain). Could you retry the same two commands on a current build and, if it
still fails, paste the full traceback from the brain console? That trace
will name the dict in one shot.
