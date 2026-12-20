# Issue #2371 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2371
- Status: **needs a platform**

## Verdict

On CachyOS with niri 26.04 the portal picker (xdg-desktop-portal-gnome)
opens and Share is accepted, but the first PipeWire frame never arrives:
the brain times out after 5 s waiting for it. `--fake --mode dry-run`
works, so the brain and the model path are fine - the break is between the
portal's Share response and the first frame of the PipeWire stream
(clients/linux portal/stream hookup).

Reproducing needs that Wayland stack: a compositor that routes screen
capture through xdg-desktop-portal + PipeWire, the gnome portal variant,
and the reporter's Intel HD 530 driver path. This environment has no
Wayland session, no portal and no PipeWire, so nothing here can observe
where the stream stalls; it needs a niri/CachyOS machine (the reporter has
offered the setup details) with a log of the portal and PipeWire sides at
the moment of Share.

## Response draft

Needs a Wayland machine to chase: the portal accepts Share but no PipeWire frame ever arrives, and dry-run works, so the fault is in the stream handshake after Share. Please run the same steps with `PIPEWIRE_DEBUG=3` and the xdg-desktop-portal logs from the moment you press Share - that will show whether the stream is created and never delivers, or never created at all.
