# Issue #884 — Add GitHub Copilot as a first-class planner provider

- Upstream: https://github.com/walidboulanouar/freefall/issues/884
- Status: **triage**

## Verdict

Feature request: a first-class `github-copilot:` planner provider using the
Copilot subscription (not GitHub Models). Depends on how Copilot exposes
programmatic access for the chosen model (API vs CLI, terms of service) -
design/investigation work, roadmap item.

## Response draft

Worth investigating: if the Copilot subscription can drive a vision model
through a supported CLI or endpoint, a `github-copilot:` adapter would mirror
`chatgpt:`. The blocker is access mechanics + ToS, not the adapter - if you
find a supported path, sketch it here and we'll scope the provider.
