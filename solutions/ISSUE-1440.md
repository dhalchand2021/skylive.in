# Issue #1440 — The published v0.2.0 Windows MSI is missing three files, so the install has no entry point

- Upstream: https://github.com/walidboulanouar/freefall/issues/1440
- Status: **already fixed**

## Verdict

The published v0.2.0 MSI lacked the launcher files, leaving no Start-menu
entry. Current packaging includes them: `clients/windows/packaging/Freefall.wxs`
stages `freefall.cmd`, `freefall-brain.cmd`, `bin\`, `brain\` and
`LICENSE.txt` (see the comment at Freefall.wxs:36 and the shortcut entry at
:54 targeting `[INSTALLFOLDER]freefall.cmd`), and `tests/test_check_msi.py`
asserts the WiX file list contains the launchers (fLaunch/fPy targets). The
release artifact simply predates the fix; a rebuilt MSI ships them.

## Response draft

Confirmed fixed in packaging since v0.2.0: the WiX source now stages
freefall.cmd and freefall-brain.cmd and wires the Start-menu shortcut to
them (tests/test_check_msi.py pins the file list). The MSI you installed
predates that - grab the next release build, or build with
scripts/build-msi.ps1 from main, and the Start-menu entry will be there.
