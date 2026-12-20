# Issue #1826 — Windows v0.3.0: Start menu entry fails with exit code 1073751882 because Smart App Control blocks the unsigned freefall-windows.exe

- Upstream: https://github.com/walidboulanouar/freefall/issues/1826
- Status: **triage**

## Verdict

Windows Smart App Control blocks the unsigned freefall-windows.exe
(exit 1073751882 = 0xC0000428) and freefall.cmd reports a generic client
failure. Two parts: signing (release process, roadmap) and a launcher
diagnostic for this specific code.

## Response draft

The exit code is STATUS_INVALID_IMAGE_FORMAT's SAC sibling -
0xC0000428 means 'the OS refused the unsigned binary'. Short term the
launcher can special-case it: when the client exits with 1073751882, say
'Smart App Control or Windows blocked the unsigned client' instead of the
generic failure - a small freefall.cmd branch with a test in
tests/test_freefall_cmd.py style. Long term the signing roadmap removes
the whole class.
