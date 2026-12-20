# Freefall GTK front-end for Linux (preview)

`freefall-linux` is a headless client: it takes one task with `--text` and exits.
This directory adds a small native GTK 3 window around it:

- a text box, **Send** button and **Talk** button (pushes to talk: record with
  `arecord`, transcribe with DeepSeek ASR, fill the text box);
- mode selectors (**Try** / dry-run, **Guide**, **Act on an app** / Background)
  with an app dropdown built from the open windows (`wmctrl`, optional);
- a **Models and keys…** dialog: saved models, add/update a model, base URL for
  local servers, API key for this session, and the safety check (`decider`).
  The chosen model and decider are written to `~/.config/freefall/config.toml`;
- **Stop task** (the client's Esc twice kill switch still works) and the
  client's stdout in a scrollable log.

It talks to the same Linux client the AppImage ships (`freefall` in
`~/.local/bin` after the one-line install, or a binary named by `FREEFALL_BIN`,
or `freefall` on `PATH`). The settings and consent files are the client's own:
`~/.config/freefall/config.toml` and `~/.freefall/client-consent.json`. A new
run whose hosted services were not accepted yet asks in a dialog before the
first frame and passes `--yes` only after you accept.

## Requirements

- Python 3.11+ with PyGObject and GTK 3 (`python3-gi`, `gir1.2-gtk-3.0`)
- the Linux client (`Freefall.AppImage`, or `freefall-linux` from
  `make build-clients`)
- `arecord` (alsa-utils) for the microphone; `wmctrl` to list open apps
- `DEEPSEEK_API_KEY` in the environment for the **Talk** button (DeepSeek ASR).
  Keys are never written to disk: a key typed in the dialog lives in this
  window's environment only; export it in your shell to keep it.

## Run

```bash
# with the AppImage installed at ~/.local/bin/freefall
export DEEPSEEK_API_KEY=...
python3 clients/linux/ui/freefall_ui.py
```

To put it on a panel or menu, point a launcher at the script. Example
JWM tray button (icon from the repository's `docs/assets` or a 48×48 copy):

```xml
<TrayButton icon="/path/to/freefall.png" popup="Freefall">exec: python3 /path/to/clients/linux/ui/freefall_ui.py</TrayButton>
```

## Notes and limits

- The Linux client refuses Drive mode (it needs the macOS app's consent flow),
  so the window offers Try, Guide and Background only.
- Background mode needs an app name (`--private NAME`): it matches `/proc`
  comm, the executable name, X11 WM_CLASS or the AT-SPI application name.
- **Try** and **Guide** stop when you move the mouse or type in another
  window, as the client documents; Background keeps acting while you use other
  apps.
- Vision-only planning: models that cannot read images (e.g.
  `deepseek-v4-pro`) are listed with a note but will not drive the screen.
- The window is a thin front-end over the same CLI: nothing is captured or
  sent until you press Send (or record with Talk) and accept the first-run
  consent.
