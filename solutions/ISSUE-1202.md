# Issue #1202 — Local Model options are very limited

- Upstream: https://github.com/walidboulanouar/freefall/issues/1202
- Status: **triage**

## Verdict

Feature request: let 'local' models use wrappers other than Ollama (e.g.
oMLX / Apple MLX) via a custom OpenAI-compatible base URL. The capability
already exists: the `openai-compatible:` provider plus the `base_urls`
config (`src/freefall/config.py`, DEFAULT_BASE_URLS) point any
OpenAI-compatible server at Freefall, and PR #581 added custom endpoints in
Settings. What's missing is only discoverability (a UI box for the local
option), not the plumbing.

## Response draft

You can do this today: set `base_urls` for `openai-compatible` (or the
Settings > custom endpoints from PR #581) to your oMLX server's `/v1` and
pick `openai-compatible:<model>`. What's fair is that the onboarding
'local' chip only offers Ollama - a follow-up could add a 'custom local
server' choice there. No plumbing change needed.
