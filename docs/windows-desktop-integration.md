# Windows desktop integration

This branch integrates the native Windows application from upstream PR #930
with current main. It preserves that proposal's authorship and the existing
Windows capture, UI Automation, private-target, frame-mapping and input
backends. It is a development build, not an official released installer.

The desktop app has an ask window, mode selector, model/key setup, private
app selection, task history, action confirmation cards, a tray icon,
companion and Guide drawings. Windows SAPI speaks replies locally when
Speak replies is enabled. Ctrl+Space push-to-talk records only while held.

Integration changes:

- A brain the app starts receives a fresh owner token in its environment.
  Each session uses a new nonce and the current protocol's two HMAC-SHA256
  proofs. The token itself is not put on the socket, in arguments, in files
  or in logs. No frame or task is sent until the brain's proof is verified.
  Commands arriving before identification are rejected.
- The native app transcribes on the computer. With the bundled MSI brain,
  Windows System.Speech receives a bounded WAV over stdin and returns text.
  With a source brain, the app prefers a downloaded Freefall speech model
  when the `local-stt` runtime is available. The text of a request and the
  selected capture scope go to the planner provider after disclosure is accepted.
- Existing MSI launcher PATH fixes and current input safety fixes are kept.

`windows-speech` needs Windows .NET Framework System.Speech and its installed
en-US recognizer. It does not install language packs or alter microphone
permissions. Unsupported languages fail with a setup message. The helper is
compiled from the packaged C# source using Windows' .NET Framework compiler
into the current user's local application data. No additional Python or
Rust package is needed for speech recognition.

Build `freefall-app` from `clients/windows` with the repository's pinned Rust
toolchain and Windows MSVC/SDK tools. A source build uses `FREEFALL_PYTHON`
to choose a Python environment with this branch installed. An MSI build
stages the app with its own brain. The repository's Windows build workflow
produces the native executable and fixture for local validation.

## Local speech model

In the Python 3.12 or 3.13 environment used for a source build, install the
optional runtime and download Parakeet before starting the app. The app
detects installed models when it starts the brain. The Windows recognizer is
available by default with the MSI and requires an installed English recognizer.

```powershell
python -m pip install '.[local-stt]'
python -m freefall speech-model install parakeet:v3
```

Remaining compatibility limits must stay visible: this does not implement
the Windows ChatGPT-plan ownership check, the Mac update system or all of
the Mac's Live/realtime UI. Real microphone, UIA targeting, DPI, task stop,
speech and installation checks must be completed on the destination PC
before this development build is treated as ready for everyday use.
