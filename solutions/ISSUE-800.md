# Issue #800 — macOS: let the app-managed brain use the planner selected in config.toml

- Upstream: https://github.com/walidboulanouar/freefall/issues/800
- Status: **triage**

## Verdict

Feature request: the app-managed brain should read the planner selected in
`config.toml` on launch (today the app's automatic brain startup uses its
own selection; Magpie edits config.toml). App-side Settings/brain-startup
behaviour; design decision for the maintainer, needs macOS to build.

## Response draft

Sensible: one source of truth for the planner. Suggest the app's brain
start reads `provider`/`model` from `config.toml` unless the user picked a
different model in the app's own Settings (app choice wins for that session,
then falls back). Needs a Mac contributor to wire and test the launch
path.
