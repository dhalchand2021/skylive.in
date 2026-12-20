# Issue #1966 — Windows: a command returns ok=true and delivers no input

- Upstream: https://github.com/walidboulanouar/freefall/issues/1966
- Status: **needs platform**

## Verdict

Windows background mode reports `ok=true` while nothing appears in
Notepad: the client delivers text as posted WM_CHAR messages
(clients/windows/src/background.rs), which modern controls (Notepad's
edit area among them) ignore - the post succeeds, so the client claims
success. A plain pyautogui write works on the same machine, proving
SendInput is the working path. Rust/Windows fix needs cargo + that OS.

## Response draft

The control test nails it: posted messages are not input, they are
notifications, and Notepad's edit is a direct-input control. The fix
direction you suggest is right - send text with SendInput (KEYEVENTF_UNICODE)
in background mode, or verify the target accepts WM_CHAR by checking the
text actually changed. A Windows contributor with cargo can land it; the
repro with `--approve` and Start-Job (no console focus) is the test
case.
