# Issue #2091 — Every task fails in ~1–2 s with 0 actions, brain never receives it (macOS 27.0.1)

- Upstream: https://github.com/walidboulanouar/freefall/issues/2091
- Status: **triage**

## Verdict

Dry-run typed tasks fail in 1-2 s with 0 actions on local
ollama:qwen3-vl:30b; brain.log shows a healthy start but no task entry,
History detail empty and Copy log copies nothing. Permissions and the
⌃Space clash were already ruled out. Without the session log the failure
could be the provider call, the instant/planner gate or the task never
reaching the brain.

## Response draft

'Brain started, no task entry' says the request never became a task -
the next hop after the client sends it. The session log the CLI prints
(`log: ...`) or the runs/ folder for that minute would show whether
`input.text.append` arrived and what error came back; brain.log only
records starts. If Copy log copies nothing, the runs/ folder file is the
one to attach. Also worth checking ollama's own log for the model call -
if the model never sees the request, it is the provider spec, not the
task path.
