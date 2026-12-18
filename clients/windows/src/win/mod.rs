//! The real Windows backends. Compiled on Windows only; every decision they
//! make lives in the OS-neutral modules next to this one, tested on any OS.

pub mod ax;
pub mod capture;
pub mod input;
pub mod jpeg;
pub mod mic;
pub mod monitor;
pub mod probe;
pub mod tray;

use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};

use freefall_client_core::backend::Backends;
use freefall_client_core::consent::Gate;
use freefall_client_core::privacy::TargetBinding;
use freefall_client_core::protocol::Mode;
use freefall_client_core::runner::{self, Args, FAKE_TARGET, RunHooks};
use freefall_client_core::session::Confirmer;
use windows::Win32::System::Com::{COINIT_MULTITHREADED, CoInitializeEx};
use windows::Win32::UI::HiDpi::{DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2, SetProcessDpiAwarenessContext};

use crate::winlist;

/// Once per process, on the thread that runs the session: per-monitor DPI
/// awareness (every coordinate is a physical pixel) and a COM apartment.
pub fn init() -> Result<(), String> {
    // SAFETY: process-wide settings, called before any window or COM object.
    unsafe {
        // Fails when already set (by a manifest): fine either way.
        let _ = SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
        let hr = CoInitializeEx(None, COINIT_MULTITHREADED);
        if hr.is_err() {
            return Err(format!("COM: {}", windows::core::Error::from(hr)));
        }
    }
    Ok(())
}

/// The app instance for `--private NAME`: the process of the topmost visible
/// window whose executable is NAME.exe (a Store app's through its frame).
/// When none matches, the error lists the windows that were considered.
pub fn find_target(name: &str) -> Result<TargetBinding, String> {
    winlist::find_target_in(
        &probe::raw_windows(),
        name,
        &probe::memo_start_time(),
        &probe::image_path,
        &probe::title,
    )
}

/// Capture, UI Automation, input and the process probe. `target` is the
/// bound instance in Private mode; None for full screen.
pub fn backends(target: Option<TargetBinding>, background: bool) -> Result<Backends, String> {
    Ok(Backends {
        capture: Box::new(capture::WinCapture::new(target)?),
        ax: Box::new(ax::WinAx::new(background)?),
        input: Box::new(input::WinInput::default()),
        probe: Box::new(probe::WinProbe),
    })
}

/// One run with the real backends and the low-level hooks: what
/// `freefall-windows` and each typed tray request do. `stop` set from another
/// thread is Esc twice from the user (the tray's Stop button).
pub fn run(
    a: &Args,
    stop: Arc<AtomicBool>,
    confirm: Option<Confirmer>,
    consent: Option<Gate>,
    owner_token: Option<String>,
    output: impl FnMut(String),
) -> Result<(), String> {
    let (backends, hooks) = setup(a, stop, confirm, consent, owner_token)?;
    runner::run_with_output(crate::CLIENT_NAME, a, backends, hooks, output)
}

/// [`run`] for push to talk: `mic` streams the microphone until the talk
/// keys are let go (see `runner::run_voice_with_output`).
pub fn run_voice(
    a: &Args,
    stop: Arc<AtomicBool>,
    confirm: Option<Confirmer>,
    consent: Option<Gate>,
    owner_token: Option<String>,
    mic: impl FnMut() -> runner::MicRead,
    output: impl FnMut(String),
) -> Result<(), String> {
    let (backends, hooks) = setup(a, stop, confirm, consent, owner_token)?;
    runner::run_voice_with_output(crate::CLIENT_NAME, a, backends, hooks, mic, output)
}

fn setup(
    a: &Args,
    stop: Arc<AtomicBool>,
    confirm: Option<Confirmer>,
    consent: Option<Gate>,
    owner_token: Option<String>,
) -> Result<(Backends, RunHooks), String> {
    init()?;
    let target = a.private.as_deref().map(find_target).transpose()?;
    let backends = backends(target, a.mode == Mode::Background)?;
    let monitor = monitor::Monitor::start()?;
    let hooks = RunHooks {
        // Unused without --private (full screen binds nothing).
        target: target.unwrap_or(FAKE_TARGET),
        // The session owns the monitor; the hooks come off when it ends.
        user_events: Box::new(move || {
            let mut events = monitor.drain();
            if stop.swap(false, Ordering::SeqCst) {
                events.extend(crate::tray::stop_events(monitor::now()));
            }
            events
        }),
        consent,
        owner_token,
        confirm,
    };
    Ok((backends, hooks))
}
