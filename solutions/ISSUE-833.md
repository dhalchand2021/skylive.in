# Issue #833 — Linux AppImage starts brain but native client exits without opening GUI

- Upstream: https://github.com/walidboulanouar/freefall/issues/833
- Status: **needs platform**

## Verdict

Linux client bug (Rust): on Archcraft/Openbox X11 the AppImage starts the
brain but the native client exits without opening a GUI (no error shown).
Needs cargo + that exact desktop to reproduce; the client's GUI path
(`clients/linux`) cannot be exercised here.

## Response draft

The client exiting silently after 'sharing your full screen' suggests it
died before the window mapped. Running the packaged binary from a terminal
(`./freefall-linux --text 'hi'`) should print the error; please paste that
line plus your distro - a Linux contributor with cargo can then fix the X11
startup path.
