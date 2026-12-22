# What an hour of Freefall costs per provider

Cloud usage is metered at the provider's current rates; Freefall does not set those rates. This guide gives a reproducible workload and calculation rather than pretending that one hourly quote applies to every model, screen, or account. Check the provider's pricing page on the day you run it and substitute the rates below. Pricing snapshot date: **20 December 2026** (the workload assumptions are fixed; rates are intentionally not copied here because they vary by model, region, modality, and account).

## Methodology & assumptions

An **active hour** means the agent is doing useful work, not merely open in the background. Two example workloads:

- **Light:** 30 planning turns/hour; about 2,000 text input tokens, one image, and 300 output tokens per turn.
- **Busy:** 120 planning turns/hour; about 2,000 text input tokens, one image, and 500 output tokens per turn.

These are planning scenarios, not measured averages. Freefall captures up to 4 frames/second, downsizes the long edge to at most 1,280 pixels and JPEG-encodes at quality 70. A 96×60 grayscale change check gates delivery: changed frames pass, with a heartbeat no less often than every 2 seconds. Ordinarily a planning turn receives one newest frame (`frames_per_turn=1`). A provider's image-token accounting depends on its image detail/tiling rules; **do not treat a JPEG byte count as image tokens**. For a rough planning estimate only, model the image as 1,000 input tokens per turn, then replace that term with the provider's documented image-token charge or observed usage. This gives 3,000 total input tokens/turn for the examples.

For a text-and-image planning API billed per million tokens:

`hourly cost = turns × ((text input tokens × input $/M + image tokens × input $/M + output tokens × output $/M) / 1,000,000)`

When image input has a separate per-image price, use `turns × (text input × input $/M + output × output $/M) / 1,000,000 + turns × image $/image`. Add separate speech-to-text, Live audio/video, tool, and network charges where applicable. Provider prompt caching can change the effective input rate. Verify actual usage from provider billing/usage reports; cache hits and retries are not represented by this simple estimate.

## Estimated hourly cost by provider

For every pay-as-you-go row, substitute the selected model's current rates in the formula above. These are **cost categories**, not one fixed price: a specific dollar figure without fixing a model and its dated input/output/image rates would be misleading. The configured default model IDs are shown so the comparison is reproducible.

| Billing type | Provider / route | Freefall default or example model | Hourly estimate |
|---|---|---|---|
| Pay as you go | OpenAI API | `openai:gpt-6-luna` (default safety decider); `openai:gpt-4o-mini-transcribe` (default STT) | Planner: calculate with selected model rates; add STT and any cloud decider calls. |
| Pay as you go | Anthropic API | `anthropic:claude-haiku-5-5` | `30 × (3,000 × input rate + 300 × output rate) / 1M` light; `120 × (3,000 × input rate + 500 × output rate) / 1M` busy, plus image charge if separate. |
| Pay as you go | Google Gemini API | `gemini:gemini-3.1-flash-lite` (doctor ping default) | Same formula using selected Gemini rates; add separately priced image/audio usage if applicable. |
| Pay as you go | OpenRouter | `openrouter:anthropic/claude-haiku-5.5` (configured planner default) | Same formula using the routed model's OpenRouter rates; routing does not make model usage free. |
| Pay as you go | DeepSeek API | `deepseek:deepseek-flash` (doctor ping default) | Same formula using selected DeepSeek rates; include separately billed speech recognition if used. |
| Subscription / account plan | ChatGPT plan sign-in (`chatgpt:` / Codex) | Plan-selected model; model may be left as `default` | No per-token estimate from Freefall. Usage is subject to the plan's limits and terms; subscription price is not an incremental hourly API charge. |
| Local runtime | Ollama / LM Studio (`ollama:<model>`, `lmstudio:<model>`) | User-selected local model | **$0 provider API charges**; electricity, hardware, and any hosted endpoint costs are not zero. |
| No-charge test | `fake:demo` | Scripted offline provider | **$0 model charges**; not representative of real model behavior. |

For a practical quote, run a representative session, inspect the provider's usage records, and divide the incremental billed amount by active minutes, multiplying by 60. Repeat for the exact model and workload; do not compare a subscription's monthly price directly with API token charges.

## What drives cost

- **Planner model and cadence:** every planning turn can incur text, image, and output charges. Freefall's built-in planner default is `openrouter:anthropic/claude-haiku-5.5`; your config can override it.
- **Frames:** the default maximum edge is 1,280 px and capture polls at up to 4 fps, but the change gate suppresses unchanged frames and the planner normally receives one frame per turn. Larger resolutions, more frames per turn, and high-motion screens raise image usage. Frame bytes are not an image-token estimate.
- **Safety checks:** a cloud decider adds metered calls for eligible actions. `--decider local` uses the on-device checker and avoids those API charges. The local checker is not a substitute for safeguards or confirmations.
- **Voice:** the default push-to-talk STT is `openai:gpt-4o-mini-transcribe`; selecting an on-device STT avoids cloud transcription charges. Opt-in full-duplex Live streams voice and screen during the session (Google's Interactions backend uses `gemini-live-duplex-1`; OpenAI Realtime is also available), so it has a different and potentially continuing audio/video billing profile than turn-based planning. Check the selected Live model's current audio and image rates.
- **Caching:** provider prompt-cache discounts may reduce eligible repeated input charges. Cache eligibility and prices are provider/model specific; do not assume all system prompts or images are cached.

## How to lower your bill

1. Use `--decider local` to avoid cloud safety-decider calls: `freefall run --decider local --text "scroll down"`.
2. Use short instant commands such as `scroll down` or `next tab`. Recognized commands are handled locally and do not need a planner call.
3. Choose local speech recognition (for example, `parakeet:v3` where installed) or disable voice if you do not need it; the default cloud STT can be billed separately from planning.
4. Use `fake:demo` for a no-key, offline dry-run while testing command flow: `freefall run --provider fake:demo --decider local --text hi`. The CLI is dry-run by default; do not add `--live` for a dry run.
5. Run an Ollama or LM Studio model locally when your hardware can handle it. This avoids provider API usage, not electricity or hardware costs.
6. Keep Live mode off unless you need its continuous, full-duplex interaction. Turn-based push-to-talk and planning are not equivalent to a continuous audio/video stream.
7. Use the smallest capable model, avoid unnecessary turns, and check the provider's actual usage dashboard after a test session. `freefall doctor --ping` makes a short billable text request to configured providers; it is not a free billing check.
