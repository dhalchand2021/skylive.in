# Issue #1665 — Windows: can't install the MSI file

- Upstream: https://github.com/walidboulanouar/freefall/issues/1665
- Status: **triage**

## Verdict

Support report: MSI install stops after an information popup (screenshot
only). Same family as #920/#925/#1462 - needs the verbose msiexec log to
identify the failing action.

## Response draft

Please rerun with `msiexec /i Freefall-windows-x64.msi /l*v %TEMP%\ff.log`
and send ff.log - it names the exact failing action. Also note any
endpoint-protection popups (the #810 family).
