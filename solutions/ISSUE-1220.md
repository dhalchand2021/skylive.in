# Issue #1220 — Local AI can still send screenshots to OpenAI

- Upstream: https://github.com/walidboulanouar/freefall/issues/1220
- Status: **already fixed**

## Verdict

The report (local planner, environment OpenAI key still used for safety
assessments) is addressed on current main: `safety/egress.py::keep_local`
is literally documented as 'public #1220' and runs from `load_config`
(`src/freefall/config.py:619`) - with a loopback planner (Ollama, LM Studio,
vLLM, loopback openai-compatible) an environment key alone never selects the
hosted safety checker or hosted speech-to-text: unnamed hosted choices are
kept local (offline 'local' checker, push-to-talk off), with plain-word
notes (`src/freefall/cli.py:1714`). A job the user *named* (config,
FREEFALL_* variable, flag) is honoured. The Start-menu brain additionally
passes `--only-named-hosted`.

## Response draft

This is fixed on main: with a local planner, a key merely present in the
environment no longer picks the hosted safety checker or speech-to-text -
they stay local unless you name them in config (see keep_local in
safety/egress.py, which cites this issue). The brain says so in plain words
at startup. Please try a current build; if you still see hosted egress with
Ollama, tell us which note line is missing.
