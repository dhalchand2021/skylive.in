# Freefall clients for Windows and Linux

Rust workspace: `core` (shared, OS-neutral), `windows`, `linux`. The macOS
client is the Swift package in `app/` (moving to `clients/macos/`). Layout,
technology choice and first tasks: `MONOREPO.md`.

```
make test-clients       # every Rust test, plus end-to-end runs against the real brain with the fake model
make test-windows       # Windows crate only
make test-linux         # Linux crate only
make build-clients      # release binaries
```

The shared tests run on any OS: the OS seams (`core/src/backend.rs`: capture,
accessibility, input, process identity) have fakes (`core/src/fakes.rs`) that
never capture the real screen or touch the real pointer or keyboard. The
end-to-end tests start the brain with the scripted fake model
(`scripts/fake_brain.py`, loopback only, no key) when `FREEFALL_PYTHON` points
at a Python with the brain installed; `make test-clients` sets it.

Try a client against a local brain, with the fakes:

```
cargo run --manifest-path clients/Cargo.toml -p freefall-linux -- --fake --text "show me a dry run"
```

On Windows, see what the built backends (process identity, window list, UI
Automation) read on your machine. They print here only and act on nothing:

```
cargo run --manifest-path clients/Cargo.toml -p freefall-windows -- windows
cargo run --manifest-path clients/Cargo.toml -p freefall-windows -- elements notepad   # add --raw for the unfiltered tree
```

Windows has a real headless entry point, alongside the Python desktop app:

```powershell
cargo build --manifest-path clients/Cargo.toml --locked -p freefall-windows
.\clients\target\debug\freefall-windows.exe --mode guide --private notepad --text "Show me the search field"
.\clients\target\debug\freefall-windows.exe --mode drive --yes-drive --private notepad --text "Type a greeting"
```

The brain must already be listening on loopback (or pass `--brain URL`).
`--yes-drive` explicitly permits real mouse and keyboard input for this run;
it is required only with `--mode drive`. Private Drive posts only while the
bound process owns the foreground window. A missing or failed native input
monitor prevents Drive. User takeover cancels pending commands and releases
the agent's held input. Esc twice within one second stops the session,
including during a native wait, and releases held input. A held Esc key does
not count as two presses. Individual confirmation requests are still denied.

Guide accepts `point X Y ["label"]`, `point #N ["label"]`, `circle`, `arrow`,
`highlight`, `clear`, and `ink.draw`, and rejects every input action. The
headless entry reports mapped marks as `guide: {JSON}` and command results
use `observed.via = "headless-guide"`. Marks carry their clipping rectangles
and expiry; clear and user Esc wipe active ink. The Python desktop app remains
the desktop entry for visible overlays, voice and Live; Rust does not provide
those UI/audio features.

For a Windows GNU build with an existing MinGW linker (MSVC is also supported
by Rust, but requires installed VS Build Tools and a Windows SDK):

```powershell
cargo check --manifest-path clients/Cargo.toml --locked --workspace --all-targets --target x86_64-pc-windows-gnu
$env:FREEFALL_PYTHON = 'C:\path\to\python.exe'
$env:PYTHONPATH = (Join-Path (Get-Location) 'src')
$env:FREEFALL_NATIVE_TESTS = '1'
cargo test --manifest-path clients/Cargo.toml --locked --workspace --target x86_64-pc-windows-gnu -- --nocapture
```

`FREEFALL_PYTHON` enables the real brain/fake model tests; without it they
explicitly report a skip. Windows unit tests inspect real process/window
identity and install/uninstall real input hooks. `FREEFALL_NATIVE_TESTS=1`
also opens a temporary Win32 fixture, checks Private capture/JPEG and UIA
Invoke/SetValue, focuses that fixture, and posts F8 plus externally tagged
Esc presses to verify native interruption, release and the latched stop.
It closes the fixture and attempts to restore the previous foreground
window. Without that opt-in, the desktop fixture test reports a skip.

Dependencies are pinned exactly in `Cargo.toml` and fixed with checksums in
`Cargo.lock`; build with `--locked`. Add one only pinned, with a reason.
