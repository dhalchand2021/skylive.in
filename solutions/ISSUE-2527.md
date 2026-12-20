# Issue #2527 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2527
- Status: **fixed on this fork**

## Verdict

On the first 400 retry, `_drop_thinking_for_retry` removed
`thinkingConfig` but left `maxOutputTokens` at the value computed for the
old (minimal/low) effort. Dropping the setting hands thinking back to the
model's default (on), so the retry could spend the whole old budget on
thinking and return no visible text - the reporter's replay showed the
three requests' budgets diverging from the visible budget of 600. Both the
Gemini adapter and Gemini Computer Use retry through the same helper.

Fixed in src/freefall/providers/gemini.py: `_drop_thinking_for_retry` now
takes the caller's `max_tokens` and recomputes
`generationConfig.maxOutputTokens = output_budget(max_tokens, None)` when
it drops the thinking setting - the same visible budget plus headroom a
fresh default-thinking request would get, never the old short number and
never headroom added twice. Both call sites pass `max_tokens`; a non-400
still never mutates the payload.

Tests in tests/test_gemini_providers.py: a minimal-effort payload retries
at 2648 (600 + headroom), a low-effort payload recalculates to the same
2648 rather than 6744, and a 503 leaves the payload untouched.

## Response draft

Fixed: when the retry drops `thinkingConfig`, it now recalculates
`maxOutputTokens` from the same visible budget (600 -> 2648 with headroom)
instead of keeping the old short number, in both Gemini and Gemini Computer
Use - so thinking coming back on cannot eat the whole reply, and the
headroom is never added twice. Covered by three assertions in
test_gemini_providers.py.
