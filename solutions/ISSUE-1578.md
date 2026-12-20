# Issue #1578 — Windows Version installed but its Not in Apps? Is this Malware? Sorry i am really confused now

- Upstream: https://github.com/walidboulanouar/freefall/issues/1578
- Status: **triage**

## Verdict

Support question: installed on Windows but Freefall isn't listed in Apps,
user wonders if it's malware. The MSI installs a Start-menu entry and
per-user files but (by current packaging) may not register an Apps-and-
Features entry the user expects; reassurance + guidance, no defect
evidence.

## Response draft

Not malware - the installer puts Freefall in the Start menu (search
'Freefall' there) rather than only in Settings > Apps. You can verify the
download against the SHA256SUMS on the release page, and the source is
right here on GitHub. If the Start-menu entry is missing too, run
`msiexec /i <path>\Freefall-windows-x64.msi /l*v %TEMP%\ff.log` once and
send the log - that would be a real packaging bug.
