# Issue #759 — Onboarding: "Configure manually" cannot pick DeepSeek

- Upstream: https://github.com/walidboulanouar/freefall/issues/759
- Status: **needs platform**

## Verdict

macOS onboarding gap: 'Configure manually' offers OpenAI, Anthropic,
Gemini, OpenRouter and Ollama chips but not DeepSeek, even though DeepSeek
is a built-in provider listed in Settings > Models. The chips live in the
Swift onboarding view; the fix is a one-line addition to the provider chip
list, but Swift cannot be compiled or tested here (no toolchain).

## Response draft

Straightforward: add the DeepSeek chip to the onboarding provider list
(the Settings > Models list already has it, so the config path exists). It's
a one-liner in the Swift view - we can't build the app in this environment,
so it needs a Mac contributor; the change should just extend the same
provider array the other chips come from.
