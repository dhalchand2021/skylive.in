# Issue #2365 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2365
- Status: **triage**

## Verdict

Two asks. The conditional one is answered and shipped in this sweep: xAI
has no sign-in client for Grok plan quota (there is no Codex-equivalent to
run `grok login` through), so a "Use my Grok plan" switch cannot exist, and
the README now says so next to both ChatGPT plan lines - the "Sign in with
ChatGPT (Mac)" bullet and a row in the provider table, naming the only
route that works today (`openai-compatible:<model>` at
`https://api.x.ai/v1` with `XAI_API_KEY`, which bills the API account, not
SuperGrok / X Premium).

The feature itself stays a triage: a subscription-spending Grok path needs
an xAI-supported login client first. #1901 (the `xai:<model>` / `grok:`
API adapter) is still open and only covers the API-key route; the Mac app
model list is unchanged because there is still no path to name.

## Response draft

README note added: there is no "Use my Grok plan" option because xAI offers no sign-in client for Grok plan quota - the API-key route (`openai-compatible` at api.x.ai/v1 with XAI_API_KEY) bills the API account, not the subscription. A real Grok-plan path waits on an xAI-supported login client, like Codex is for ChatGPT.
