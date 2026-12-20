# Issue #1594 — A Linux brain treats itself as macOS unless the client names a platform

- Upstream: https://github.com/walidboulanouar/freefall/issues/1594
- Status: **fixed on this branch**

## Verdict

Confirmed: `local_platform()` returned 'macos' for every non-Windows OS,
so a brain running on Linux resolved a client's missing platform to
macOS - ctrl shortcuts were written as cmd, and the gate's key rules
(macOS-as-navigation, shell denials) followed the wrong platform.

Fixed on this branch: `src/freefall/platforms.py::local_platform()` now
returns 'linux' on `linux*` (windows/win32, macOS otherwise), with a
docstring citing this issue; `tests/brain_host.py`'s host helper maps
linux->linux, and `tests/test_platform.py` pins the new behaviour plus the
import-time SYSTEM_PROMPT matching the running OS. Targeted platform,
prompt, instant and gate tests: 417 passed.

## Response draft

Confirmed and fixed: `local_platform()` said 'macos' for any
non-Windows OS, so a Linux brain applied macOS shortcut rules when the
client named no platform. It now returns 'linux' on linux*, with tests
pinning the prompt and gate behaviour. Thanks for the precise trace
(cli.py -> resolve_platform -> local_platform); please retry on a Linux
brain with a client that doesn't send `platform`.
