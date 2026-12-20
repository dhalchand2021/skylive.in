# Issue #2417 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2417
- Status: **needs a platform**

## Verdict

On Ubuntu 26.04 GNOME Wayland (no Xorg session at all) Background mode
dies before any action:

```
portal: org.freedesktop.portal.Error.NotAllowed: An app id is required
```

Capture, Guide and the offline demo all work; the failure is at the
GlobalShortcuts stop-shortcut binding - the gnome portal rejects the
session for a missing app id, and with no X11 there is no Esc-twice
fallback, so Background is unusable on the system. Related: #2297 (the
desktop entry / app id), #1666, #1358, and the Hyprland sibling #2392.

Reproducing and fixing this needs an Ubuntu GNOME Wayland machine with
those exact portal versions (xdg-desktop-portal 1.21.1,
xdg-desktop-portal-gnome 50.0) to see which side drops the app id - the
desktop file, the portal activation, or the request. This environment has
no Wayland session, portal or GNOME, so nothing here can observe the
handshake. The reporter has offered to test patches on the setup.

## Response draft

The stop-shortcut handshake is what fails: the GNOME portal rejects the GlobalShortcuts session with "An app id is required", and Ubuntu 26.04 has no X11 fallback. This needs a GNOME Wayland machine with those portal versions to pin down where the app id is dropped (likely next to #2297's desktop entry) - please run the same command with `G_MESSAGES_DEBUG=xdg-desktop-portal` and the gnome-portal log; we will patch from there.
