# Issue #1995 — Freefall v0.3.0 repeatedly stops mid-task, freezes screen capture, and disconnects from brain on macOS

- Upstream: https://github.com/walidboulanouar/freefall/issues/1995
- Status: **triage**

## Verdict

Broad reliability report (MacBook Air, ChatGPT Plan + Codex, Whisper
small): tasks stop after one or a few actions, brain reconnects during
tasks, screen recognition looks stale, answers not inserted into
documents. No logs attached; the symptoms match several known and fixed
areas (stale frames, connection drops, insertion paths) and each needs
its own trace.

## Response draft

These are several different bugs wearing one report, and we need the
logs to separate them: the session JSONL (the `log:` line the CLI
prints, or the runs/ folder) plus the exact task text for one failing
multi-step run would tell us whether it is frame staleness (a stopped
frame gate), a reconnect mid-task (the brain restarts the task by
design), or a provider truncation. If you can attach one log from a run
that 'stops after one action', we will split it into issues - the
reconnect message you quoted is already the known stop-ask-again path,
so the question is why the connection dropped.
