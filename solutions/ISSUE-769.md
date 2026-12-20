# Issue #769 — Plan with a Cursor subscription, and refuse until tool lockdown is proven

- Upstream: https://github.com/walidboulanouar/freefall/issues/769
- Status: **triage**

## Verdict

Feature/design discussion: a `cursor:` provider that plans through the
Cursor CLI subscription, explicitly gated on proving tool lockdown first
(the reporter refuses the feature until sandboxing is demonstrated).
Substantial design work (auth, tool surface audit, trust model) - roadmap
material; the `chatgpt:` provider is the precedent but Codex's sandboxing
story is what made it acceptable.

## Response draft

Appreciate the 'prove the lockdown first' stance - that's exactly the bar
`chatgpt:` had to clear. Suggest keeping this as the design issue: enumerate
what tools a Cursor session could reach, what the CLI's own sandbox
guarantees, and only then sketch the adapter. No code until that's written
down.
