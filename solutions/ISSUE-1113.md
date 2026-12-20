# Issue #1113 — doctor --ping skips the configured Vercel AI Gateway model

- Upstream: https://github.com/walidboulanouar/freefall/issues/1113
- Status: **fixed on this branch**

## Verdict

Reproduced: `_ping_specs()` only iterates `DEFAULT_PING_MODELS`
(openai, anthropic, gemini, openrouter, deepseek). Vercel has no entry —
and cannot have a sensible default, since the gateway ships no default
model — so with `provider = "vercel:<model>"` and `AI_GATEWAY_API_KEY` set,
`freefall doctor --ping` pinged nothing and still printed "All good", while
`--ping-spec vercel:<model>` did reach the API and reported the failure.

## Fix

`src/freefall/cli.py`, `_ping_specs()`: after the existing
adapter-matching list, add the configured provider when its own vendor
holds a key and the selection is not already covered:

```python
if cfg.provider and cfg.api_key(selected) and cfg.provider not in specs:
    specs.insert(0, cfg.provider)
```

So the brain's actual selection is the model checked; keyed vendors with
defaults keep their current behaviour (including the alias substitution
`claude:chosen` for anthropic, and Gemini Live not turning into a live
session). No key for the selected vendor still yields no ping.

## Test

`tests/test_doctor_ping.py`:
- `test_a_configured_vendor_with_no_default_model_is_still_pinged` —
  vercel selection alone, and selection-first alongside another keyed vendor
- `test_no_key_for_the_selected_vendor_adds_nothing`
- all 9 pre-existing ping tests unchanged.
