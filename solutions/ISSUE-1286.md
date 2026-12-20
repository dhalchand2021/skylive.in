# Issue #1286 — [Feature Request] Support local deployment of the decision model SingVL-S1-4B for on-premise decision-making to prevent privacy leakage

- Upstream: https://github.com/walidboulanouar/freefall/issues/1286
- Status: **triage**

## Verdict

Feature request: support a local decision model (SingVL-S1-4B) for
on-premise planning to avoid cloud egress. Freefall's decider/provider
architecture already accepts self-hosted OpenAI-compatible servers
(`structured:` deciders over loopback, `openai-compatible:` providers), so
the pattern exists; integrating a specific new model is roadmap work -
licensing, weights, and a vision-capable prompt fit.

## Response draft

The architecture already fits: any OpenAI-compatible local server can be
a provider or a structured decider over loopback (and egress.py treats
loopback self-hosted servers as local). What SingVL needs on top is a
check: does it do vision + tool-style structured output at planner quality?
If you can serve it behind an OpenAI-compatible endpoint, trying
`openai-compatible:<model>` against it is the zero-code experiment - report
the result here and we can decide whether a named adapter is worth it.
