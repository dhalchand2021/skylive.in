# Issue #1806 — macOS first launch can pick gemma3:1b over gemma3:4b for screen tasks

- Upstream: https://github.com/walidboulanouar/freefall/issues/1806
- Status: **triage**

## Verdict

First-launch model pick can choose gemma3:1b over gemma3:4b because
Ollama's list order decides, and only the 4B sees images - the Python
first-launch selection reproduced by the reporter. Fix direction: filter
the candidate list by vision capability (or prefer the larger gemma3
variant) before offering it for screen tasks.

## Response draft

List order is not a capability test - the picker should ask the model
list (or a small built-in table) which entries are vision-capable and only
offer those for screen tasks, falling back with a clear message when none
are. Your repro with 1B+4B installed is the regression test; a PR that
filters on capability (and logs why a model was skipped) would be
welcome.
