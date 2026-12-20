# Issue #1462 — Windows 11: v0.2.0 MSI installer closes before installation completes

- Upstream: https://github.com/walidboulanouar/freefall/issues/1462
- Status: **triage**

## Verdict

Support report: v0.2.0 MSI window disappears mid-install; Freefall not
usable after. No msiexec log or Windows build detail; same family as
#920/#925/#1190 (installer failures need the verbose log to act on).

## Response draft

Please rerun the install with a log and send it:
`msiexec /i Freefall-windows-x64.msi /l*v %TEMP%\ff.log` - the failing
action will be named in ff.log. Also note whether an endpoint-protection
tool intervened (the #810 family). Without the log this stays in the
installer-failure cluster.
