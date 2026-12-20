# Issue #1276 — Add `OLLAMA_API_KEY` support: Bearer auth is implemented but not wired to the `ollama` vendor

- Upstream: https://github.com/walidboulanouar/freefall/issues/1276
- Status: **already fixed**

## Verdict

The request - wire `OLLAMA_API_KEY` so Bearer-authenticated Ollama
gateways work - is present on current main: `DEFAULT_KEY_ENVS["ollama"] =
["OLLAMA_API_KEY"]` (`src/freefall/config.py:38`, overridable via
`[keys] ollama = ...`), resolved by `Config.api_key()`, and
`OpenAICompatibleProvider` already sends `Authorization: Bearer` when a key
resolves (`src/freefall/providers/openai_compatible.py:75`). Stock local
Ollama (no auth) is unaffected.

## Response draft

Already wired on main: `OLLAMA_API_KEY` (or `[keys] ollama` in config)
is resolved like any other vendor key and sent as a Bearer token by the
openai-compatible path, which the `ollama:` spec uses. No auth required for
stock local Ollama; a gateway with a key just needs the env var set.
