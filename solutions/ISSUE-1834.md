# Issue #1834 — Windows CLI live: answering the terminal confirmation moves focus to the terminal, so the confirmed `type` lands there, and the run still ends "done"

- Upstream: https://github.com/walidboulanouar/freefall/issues/1834
- Status: **needs platform**

## Verdict

Windows CLI live: answering the terminal confirmation moves focus to the
terminal, so the subsequent `type` lands in the terminal, and the run still
ends 'done'. Focus restoration after the y/N prompt in the Python executor;
needs Windows to reproduce and verify.

## Response draft

The confirm prompt must return focus to the target window before the
queued line runs (capture the foreground HWND before prompting, restore
after) - otherwise `type` goes to the console. The run also shouldn't end
'done' when the typed text demonstrably landed elsewhere; a post-type focus
check would catch it. Needs a Windows contributor; the notepad repro is
the test.
