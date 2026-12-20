# Issue #1260 — Windows: `freefall run --live` (Python CLI) posts macOS keycodes, mangles typed text, and confirm-gates every `type`

- Upstream: https://github.com/walidboulanouar/freefall/issues/1260
- Status: **needs platform**

## Verdict

Windows bugs in the Python CLI's live mode on v0.2.0: (1) posted key
events show macOS virtual keycodes (`cmd=0x37`, `return=0x24`), so the
Start menu never opens; (2) `type` delivers `hello ` + 'l' x13; (3) every
type/press gates on confirmation because the focused element is never known
on Windows. Current main already has a Windows input backend with a VK
table and KEYEVENTF_UNICODE (`src/freefall/act/windows.py`, picked by
`act/backend.py::live_backend` on win32) - the reporter's event log format
(CGEvent flags) suggests0.2.0 was still posting through the Quartz path.
Needs a Windows machine on current main to confirm; the element-known gate
(#3) is a separate Windows focus-reading gap.

## Response draft

Three parts, and the first may already be fixed: current main picks a
Windows backend with a proper VK table on win32 (act/windows.py), whereas
your log shows Quartz-style events. Could you retry `freefall run --live`
on a current build? (2) the unicode typing collapse and (3) the
focused-element gate would remain - for those, a log of the posted events
plus whether UI Automation reports the focused element would tell us whether
it's the backend or the focus reader.
