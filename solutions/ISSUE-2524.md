# Issue #2524 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2524
- Status: **fixed on this fork**

## Verdict

The OpenAI Realtime adapter yielded every
`conversation.item.input_audio_transcription` event as `transcript_in`
without looking at its `item_id`. In the reporter's scripted replay: item A
speaks, item B speaks, a delta `New ` for B arrives, then A's late delta
`Old` and final `Old.` land and overwrite the caption the user is reading
from B.

Fixed in src/freefall/live/openai.py: `events()` tracks the newest user item
from `conversation.item.created`; a transcription delta or `completed` whose
`item_id` belongs to an older item is dropped (late), events without an id
pass through, and only the current item's text reaches `transcript_in`.
This is the input-transcription side only - it is separate from #1807,
which is about Gemini's caption handling.

Tests: scripted adapter events (A then B, with A's late delta and final
after B's) yield only A's own text before B starts and only B's after it.

## Response draft

Fixed: the adapter now keys captions to the newest user item by item id -
a late delta or final from the previous utterance is dropped instead of
overwriting the current caption, and events with no item id still pass.
Covered by a scripted-event test through the real adapter.
