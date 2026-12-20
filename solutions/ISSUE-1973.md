# Issue #1973 — macOS: optionally duck system output while push-to-talk is active

- Upstream: https://github.com/walidboulanouar/freefall/issues/1973
- Status: **triage**

## Verdict

Feature request: opt-in output ducking during push-to-talk on macOS -
lower the default output volume while the talk key is held, restore on
release and on every exit path, respecting a manual volume change made
mid-talk. CoreAudio device volume in the Swift client.

## Response draft

The spec is thorough - especially restoring on every exit path and
deferring to a manual volume change, which are the two ways ducking
features usually leak. Implementation is CoreAudio
`kAudioHardwareServiceDeviceProperty_VirtualMainVolume` on the default
output device, captured at talk-start and restored in a defer that covers
stop, escape, mic failure, stall and quit. An opt-in setting defaulting
to off matches the disclosure story (audio behavior the user can see).
A Mac contributor could build this against the existing talk-shortcut
state machine.
