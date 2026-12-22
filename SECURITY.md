# Security

Freefall can see your screen and, in `--live` mode, control your mouse and keyboard. Treat it like any tool with those powers.

## Reporting a vulnerability

Please report privately to the maintainers (open a private security advisory on this repository). Do not open a public issue for vulnerabilities. We aim to reply within 7 days.

## Linux preview (AppImage and `freefall-linux`)

- **Terminal client.** `freefall-linux`, also bundled in the AppImage, is a terminal program for X11 and Wayland with no window or menu bar. What has run where is in the Linux client section of `clients/README.md#linux-client`.
- **Consent before the first frame.** A real run with `--text` asks in the terminal once per recipient set, naming the hosted services and the brain if it is on another machine; accepted names are remembered in `~/.freefall/client-consent.json`. A recipient set with no remembered acceptance needs a terminal or `--yes`; without one it sends no frame. `--yes` accepts without asking; `--fake` sends the fixture frame without asking. A run without `--text` only checks the connection and sends nothing. `--private NAME|pid:N` binds one app for accessibility and actions; on Wayland the captured window is still the window the user picks in the ScreenCast portal, which does not report its owning process.
- **Modes and stop monitor.** Dry-run is the default; the headless client refuses drive mode (`--mode drive`) and sends no mouse or keyboard input. Background mode needs `--private` and a working stop monitor (Esc twice on X11 via XInput2, or a bound GlobalShortcuts shortcut on Wayland); without one only dry-run and guide run. Background mode acts through AT-SPI, not the pointer or keyboard.
- **Owner proof.** When the AppImage starts its bundled brain, it gives it a fresh owner token; before the brain proves the token back the client sends only the session handshake (metadata and the owner proof), with no screen frame or action, and it stops with "brain not verified" otherwise. A brain started elsewhere (no launcher token) is used after consent and named "brain not verified".
- **Passwords and frames.** AT-SPI password field values are never read. Linux frames are not pixel-redacted (unlike the macOS app): a full-screen run sends what is on the shared display. On Wayland, Private mode captures the window the user picks in the portal; the portal does not say which process owns it.

## What the project guarantees

- **Disclosure first.** The app streams the whole screen to the model you pick by default and says so on one screen, accepted once, before any frame is sent; the menu bar shows what is sent and to whom while it runs. Private mode sends one app only. The command line injects nothing unless you pass `--live` and confirm at the prompt.
- **Kill switch.** Esc twice within 1 s stops the run and releases held keys. Real mouse or keyboard input pauses the agent. `--live` refuses to start if the listen-only input tap cannot be installed.
- **Confirmation for irreversible actions.** Sending a message or email, deleting, purchases and payments, and entering credentials ask first (the user can turn these off; quitting an app or closing a window or tab still asks). See the Safety section of the README.
- **Passwords stay out.** Password and secure text field values are never read or sent. On macOS the app also blacks out password fields in every frame before it is encoded. The focused password field is always covered, wherever it is: on the whole screen the focused application's focus is checked (so a prompt in another app's panel counts), in Private mode the shared app's. When the app cannot tell whether the focused element is a password field, cannot read its bounds, or does not have Accessibility access, it sends no frame. Other password fields of the front app (or the shared app) are hidden on a best-effort basis, from a scan refreshed at most every half second. Chrome and other Chromium browsers are asked to expose their page content to Accessibility. When a browser reports the page as the focused element, the app asks the page for its focused element and then for the element at the caret. No frame is sent when the page shows no content to Accessibility, when a read fails, or when neither answers and a check of that page has not yet found it free of password fields. While a session runs, these browsers build accessibility trees, which costs them some CPU and memory. This browser path has not yet been checked on a real Mac, so for now treat password fields in Chrome and other Chromium browsers as best effort. While frames are held for more than about 2 s, the app says why and the agent pauses instead of acting on an old screenshot; if the hold lasts, the run stops and names the cause. Fields an app does not report to Accessibility, custom controls, and the Python-only capture of `freefall run` are not covered.
- **No remote telemetry.** Timing logs are local JSONL files under `runs/`. Nothing is sent anywhere except the model and decision providers you configure.
- **No keys on disk.** Keys are read from environment variables at call time. Config files only name the variable. Logs record variable names, never values. Provider error messages are reduced to the error text.
- **Pinned dependencies.** Exact versions in `pyproject.toml`.

## What you should know

- Screenshots of your screen are sent to the model provider you choose, and to the decision provider for risk and verification checks. Use a local server (`ollama:`, `lmstudio:`) if that is not acceptable.
- `runs/*.jsonl` contains the prompts, typed text and model output. Keep it private.
- Exclude apps from capture with `--exclude-app <bundle id>` (for example a password manager).
- Command line: grant Screen Recording, Accessibility and Input Monitoring only to the terminal you run it from. Mac app: grant Screen Recording, Accessibility and Microphone to Freefall itself (Input Monitoring only if macOS asks), not to a terminal.
