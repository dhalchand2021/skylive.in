# Issue #1931 — macOS: quitting or restarting the app kills the brain with SIGTERM before it cleans up

- Upstream: https://github.com/walidboulanouar/freefall/issues/1931
- Status: **fixed on this branch**

## Verdict

Confirmed: `freefall serve` had no SIGTERM handler, so the app's quit
(BrainProcess.stopNow sends SIGTERM first) killed the brain at once:
Session.close never ran (task not settled, live session not stopped,
stores not closed) and `control-<port>.sock` was left behind - the
reporter found 10 leaked sockets after one Swift test run.

Fixed on this branch (commit `bfe16d2`): `cmd_serve` turns the first
SIGTERM into KeyboardInterrupt so serve unwinds through the same cleanup
as Ctrl+C (exit 0; the default is restored so a second SIGTERM still
kills a hung brain), and `serve()` unlinks the unix socket file that
asyncio does not remove on close (the #808 half). Test:
`tests/test_serve_sigterm.py` (exit 0 + socket gone).

## Response draft

Fixed: SIGTERM now shuts the brain down exactly like Ctrl+C - tasks
settled, stores closed, control socket removed - and a second SIGTERM
still force-kills, so stopNow()'s 3 s SIGKILL fallback stays meaningful.
Your reproduction script is now the regression test. Thanks for the
signal-by-signal table; it made the two halves (handler + unlink)
obvious.
