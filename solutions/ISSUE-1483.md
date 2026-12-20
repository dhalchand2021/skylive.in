# Issue #1483 — A reply cut at max_tokens runs its half-written last line

- Upstream: https://github.com/walidboulanouar/freefall/issues/1483
- Status: **already fixed**

## Verdict

Truncated-reply bug: a reply cut at max_tokens flushed its half-written
last line, running `click 640 3` when the model meant `click 640 300`.
Current main already guards this: `src/freefall/brain/loop.py` checks
`provider.timing.truncated` with a non-empty parser buffer before flushing
and instead logs `reply_cut`, prints 'reply cut at the token limit: ...
did not run', and tells the model its last line was cut and must be
resent - the reporter's exact example appears in the code comment.

## Response draft

Already fixed on main: when the stream ends truncated with a partial line
in the buffer, the line is dropped (never run), logged as reply_cut, and
the model gets feedback to resend it - the comment in brain/loop.py uses
your exact `click 640 300` -> `click 640 3` example. Please try current
main; if a cut line still executes, tell us which provider's timing flag
stayed false.
