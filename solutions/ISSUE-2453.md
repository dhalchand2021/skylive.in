# Issue #2453 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2453
- Status: **fixed on this fork**

## Verdict

Two holes in `freefall doctor` for `provider = "openai-compatible:<model>"`,
which needs no API key (its default base URL `http://localhost:8000/v1` is
loopback, and a custom port comes from `[base_urls]`):

- The generic first branch fired whenever no key was set anywhere: "No model
  is reachable: no API key in the environment and no local server running",
  suggesting `OPENROUTER_API_KEY` or Ollama - neither of which applies to a
  keyless local server that answers.
- `_local_servers` only probed `ollama`, `lmstudio` and `vllm`, so a healthy
  `openai-compatible` server never entered `local_up`, and `_ping_specs` only
  pinged vendors with keys, so the selected model was never asked even when
  it was reachable.

Fixed in src/freefall/cli.py: `openai-compatible` joins the local-server
probe tuple and `LOCAL_SERVERS` (display name and start hint), a
keyless-local branch in `_model_fixes` reports "not serving any model at
<base_url> ... This vendor needs no API key" instead of the no-key message,
and `_ping_specs` pings the keyless selected `openai-compatible` model so
"All good" is backed by a real answer. Ollama/LM Studio/vLLM keep their
current keyless behaviour.

Tests in tests/test_doctor_local_servers.py: the probe reaches an
OpenAI-shaped `/models` on the default port, the keyless fix names the
server and never says "No model is reachable", and the selection appears in
`_ping_specs` with no key set.

## Response draft

Doctor no longer demands a key for `openai-compatible`: the local-server
probe and the ping both cover it (so a healthy server yields "All good"
backed by a real request), and a down server now says "not serving any model
at <base_url> ... This vendor needs no API key" instead of "No model is
reachable". Covered by three new tests in test_doctor_local_servers.py.
