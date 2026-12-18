# Freefall on Arch Linux

Freefall runs from a terminal on X11 and Wayland. Start with the simulated demo, then try a typed request on a non-sensitive desktop. For the fixes in this fork and the proposals still under review, see the [Linux integration notes](linux-pulls.md).

## Build from source on x86_64

These commands assume a fresh checkout. The first command performs a full Arch upgrade. If you already have current Rust and Cargo, omit `rust` since [rustup](https://archlinux.org/packages/extra/x86_64/rustup/) conflicts with the distribution’s Rust package. Run the build as your normal user.

```bash
sudo pacman -Syu --needed base-devel git rust uv portaudio at-spi2-core
git clone https://github.com/aryansondharva/freefall.git
cd freefall
uv venv --python 3.12 .venv
echo "$XDG_SESSION_TYPE"
```

Using Python 3.12 keeps the project independent of Arch’s rolling system Python. If you already have a working checkout, start with the build for your session below.

### Wayland

The command below uses KDE Plasma. Replace the last package with the backend for your desktop. Omit `wireplumber` if you already use another PipeWire session manager.

| Desktop | Screen sharing backend |
|---|---|
| KDE Plasma | `xdg-desktop-portal-kde` |
| GNOME | `xdg-desktop-portal-gnome` |
| Hyprland | `xdg-desktop-portal-hyprland` |
| Sway | `xdg-desktop-portal-wlr` |

```bash
sudo pacman -S --needed clang libpipewire pipewire wireplumber xdg-desktop-portal xdg-desktop-portal-kde
pkg-config --modversion libpipewire-0.3 libspa-0.2
FREEFALL_PIPEWIRE=1 make app
```

Arch ships both development interfaces in [libpipewire](https://archlinux.org/packages/extra/x86_64/libpipewire/files/). The [ArchWiki portal table](https://wiki.archlinux.org/title/XDG_Desktop_Portal) lists desktop support for ScreenCast and GlobalShortcuts separately. Screen sharing can work even when Background actions are unavailable.

### X11

For a native X11 session, you can omit the Wayland dependencies.

```bash
FREEFALL_PIPEWIRE=0 make app
```

The [client](../clients/linux/src/display.rs) selects Wayland when both display variables are set, as with XWayland. Use the Wayland build in that case.

## Check the installation

```bash
make demo
make doctor
build/linux/freefall --check
make open
```

- `make demo` uses simulated input and a scripted model without an API key. Look for a verified brain and a dry-run reply. If port 8765 is occupied, stop your own separate brain first.
- `make doctor` reports the session and provider configuration. It does not prove that a portal will grant capture.
- `build/linux/freefall --check` probes display, accessibility and shortcut support without opening a share picker. The desktop can still decline a request.
- `make open` checks the connection and exits without sending a screen. The launcher lives at `build/linux/freefall`, also available as `freefall-linux` after activating the virtual environment.

Configure a [vision model](../README.md#use-your-desktop) before trying real capture. **Dry-run prevents input but may send screenshots to a hosted provider.** Close sensitive windows and check the disclosure before approving.

```bash
build/linux/freefall --mode dry-run --max-width 1280 --text "Describe the active window"
```

The default scope is the whole screen. For one app, add `--private Firefox` with Firefox open, or use `--private pid:1234` with the actual process ID. Use a non-sensitive test window first.

- **Wayland** · The [portal client](../clients/linux/src/portal.rs) cannot verify window ownership. Choose the intended window yourself. Cancel if the picker only offers a monitor or if the window is wrong.
- **X11** · Private capture waits for a complete repaint after redirect or resize. If the first frame times out, expose the target, let it redraw and retry. The client chooses the monitor containing the largest part of the topmost target window.

## Optional voice and GTK window

For one spoken request, install the PipeWire recorder or use an existing `parecord`. Configure speech recognition before starting. For example, use `FREEFALL_STT=whisper-local` if you already run a compatible local Whisper server.

```bash
sudo pacman -S --needed pipewire-audio
command -v pw-record || command -v parecord
build/linux/freefall --voice
```

The microphone starts after the disclosure. Press Enter to finish or Ctrl+C to quit. Recording lasts at most 120 seconds. Audio streams to the brain during recording. A hosted transcription service can receive it if you configure one.

For a graphical prompt, install GTK 4 and PyGObject for the system Python. The prompt uses your configured model. It starts its own brain on a free loopback port and verifies the connection before enabling Ask.

```bash
sudo pacman -S --needed gtk4 python-gobject
build/linux/freefall prompt
```

The prompt uses full-screen dry-run mode. Use the terminal for `--private` and Background. The same options work after the AppImage filename.

## Background and stop shortcuts

Background requires `--private APP`, an accessible target and a working stop monitor. Linux uses numbered AT-SPI controls. A request such as “next tab” can go to the planner, so review the configured recipients first. The headless client refuses Drive.

On X11, press Escape twice. On Wayland, use the GlobalShortcuts binding. A portal that requires an installed desktop ID can use `FREEFALL_APP_ID` with the ID of your installed Freefall desktop entry. On Hyprland, bind `ai.freefall.app:freefall-stop` (or your configured ID). If the compositor omits the key description, press your shortcut once when prompted within 30 seconds. The next press stops the run. A lost shortcut session also stops it.

## Troubleshooting

| Symptom | Next check |
|---|---|
| No picker or first frame | Run `systemctl --user status pipewire wireplumber xdg-desktop-portal` if using WirePlumber. Verify the desktop backend above and the PipeWire build. See [capture proposals](linux-pulls.md#capture-and-privacy). |
| Private mode cannot find an app | Check that the [AT-SPI accessibility bus](https://archlinux.org/packages/extra/x86_64/at-spi2-core/) is available. On Wayland the app must appear on that bus. Try a simple GTK app with sample text. |
| Background is refused | It needs `--private` and a working stop monitor. X11 uses XInput2 for Escape twice. On Wayland, confirm the shortcut the portal actually binds. If unavailable, use dry-run or guide. The [CLI](../clients/core/src/runner.rs) refuses Drive mode. |
| Python reports a Quartz error | Use `build/linux/freefall` for Linux capture. The Python service handles planning. |
| Inference is slow | Lower `--max-width`. Scaling uses a whole-number divisor, so a 1920 px screen at a 1280 px limit produces a 960 px frame. |

## Optional X11 integration test

Install the virtual display and GTK fixture packages. The test harness forces X11 and uses a private session bus, including when launched from Wayland.

```bash
sudo pacman -S --needed xorg-server-xvfb dbus python-gobject gtk3
make e2e-linux
```

The test starts the AT-SPI registry directly. Check the retained logs in `.scratch/linux-e2e.*` if a fixture fails. A passing Xvfb test covers X11 and AT-SPI. A live portal session still needs its own test.
