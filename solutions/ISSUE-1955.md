# Issue #1955 — Avoid blocking file I/O and subprocess calls inside async functions

- Upstream: https://github.com/walidboulanouar/freefall/issues/1955
- Status: **fixed on this branch**

## Verdict

Confirmed: three spots did blocking work directly on the asyncio event
loop - `_start_windows_control` published the endpoint JSON with
mkstemp/write/os.replace, `Bench.fixture_up` and the bench cleanup ran
`pkill`/`open` with subprocess.run, and `Bench.client_up` opened the
client log synchronously.

Fixed on this branch (commit `0fad498`): the endpoint publish runs via
`asyncio.to_thread`, pkill/open run as child processes
(`create_subprocess_exec`), and the log open runs in a thread. The
blocking `say`/`afconvert` helper is a synchronous function outside the
loop's reach (unchanged). Bench/server tests: 169 passed, 1 skipped.

## Response draft

Fixed as suggested: to_thread for the file work, child processes for
pkill/open. The event loop no longer stalls while FixtureApp starts or
the endpoint file is written, which is exactly the class of stall that
makes a brain look hung. Thanks for listing the sites - the bench
`say`/`afconvert` helper is a sync function called outside async code,
so I left it; shout if you saw it on the loop too.
