# Issue #1838 — doctor: 0.5s probe timeout falsely reports Ollama as not running on large model libraries (+ Windows localhost IPv6 delay)

- Upstream: https://github.com/walidboulanouar/freefall/issues/1838
- Status: **fixed on this branch**

## Verdict

Confirmed: `_local_servers` used a flat 0.5 s timeout on connect AND
read, so a healthy Ollama streaming a large /models JSON was reported
`not running`, and `localhost` could stall on Windows' ::1-first
resolution.

Fixed on this branch (commit `cbc9fce`): the probe keeps a 0.5 s connect
but reads for 5 s, and `localhost` URLs are probed as 127.0.0.1 (status
text still shows the configured URL). Test:
`tests/test_doctor_local_servers.py::test_probe_maps_localhost_to_ipv4_and_reads_big_lists`.

## Response draft

Fixed: doctor's local-server probe now reads big model lists for up to
5 s (connect stays quick) and probes `localhost` as 127.0.0.1 so a Windows
::1 delay can't hide a working server. A large Ollama library should show
`reachable at ... (N models)` now. Thanks for the precise diagnosis -
the flat timeout was exactly the bug.
