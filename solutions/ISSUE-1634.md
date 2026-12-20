# Issue #1634 — OpenAI Realtime Live mode sends unconditional response.create while a response may still be active

- Upstream: https://github.com/walidboulanouar/freefall/issues/1634
- Status: **triage**

## Verdict

Realtime Live gap: `send_tool_result()` and `send_text()` in
`src/freefall/live/openai.py:170-186` emit `response.create` unconditionally
while a response may still be active - the server can reject or interleave
them. Fix direction: track the active response id from the event stream and
queue/cancel before creating a new one. Needs the reporter's event trace to
pin the exact sequence before changing the session state machine.

## Response draft

Agreed the unconditional `response.create` is wrong - the events already
tell us when a response is active (response.created / .done), so the send
paths should wait for idle (or cancel the in-flight response first). If you
can attach the event log from a double-send failure, that pins the ordering
the fix must keep, and the change is contained to live/openai.py.
