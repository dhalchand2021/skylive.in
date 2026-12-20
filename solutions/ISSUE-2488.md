# Issue #2488 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2488
- Status: **needs platform**

## Verdict

Freefall 0.2.0 (ARM64, macOS 27.3) crashes while acting on its own
settings in Background mode: two voice requests to open/change Freefall's
settings were transcribed and started (history shows it opening Freefall and
pressing Cmd+,), then the app quit. Local Whisper Small handled the
transcription.

The crash report is against the packaged app, and reproducing it needs a
Mac with Background mode, local Whisper, and a voice request that targets
Freefall's own settings pane - hardware and OS this branch cannot run (the
offline suite is the verification floor here). The likely area is the
click/type sequence against an app that is also the one being driven (the
"acting on itself" case), but without the crash report's stack or a Mac
repro, a fix would be a guess.

## Response draft

Needs a platform: reproducing this needs a Mac running Background mode with
local Whisper and a voice request against Freefall's own settings, plus the
crash report's stack trace. If you can attach the crash log (from
`~/Library/Logs/DiagnosticReports`) we can pinpoint whether the quit is in
the click path or the app acting on its own window.
