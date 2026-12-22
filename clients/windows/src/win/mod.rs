//! The real Windows backends. Compiled on Windows only; every decision they
//! make lives in the OS-neutral modules next to this one, tested on any OS.

pub mod ax;
pub mod capture;
pub mod input;
pub mod jpeg;
pub mod monitor;
pub mod probe;

use freefall_client_core::backend::Backends;
use freefall_client_core::privacy::TargetBinding;
use windows::Win32::System::Com::{COINIT_MULTITHREADED, CoInitializeEx};
use windows::Win32::UI::HiDpi::{
    DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2, SetProcessDpiAwarenessContext,
};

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

/// Reject an elevated administrator token. Never request elevation.
pub fn require_standard_user() -> Result<(), String> {
    #[link(name = "shell32")]
    unsafe extern "system" {
        fn IsUserAnAdmin() -> i32;
    }
    // SAFETY: no parameters or caller-owned memory.
    if unsafe { IsUserAnAdmin() } != 0 {
        return Err("run Freefall from a non-administrator terminal".into());
    }
    Ok(())
}

pub fn check_identity(name: &str, bound: TargetBinding) -> Result<(), String> {
    let image = probe::image_path(bound.pid).ok_or("missing process image")?;
    if !freefall_client_core::governance::trusted_image(name, &image)
        || probe::start_time(bound.pid) != Some(bound.start_time)
    {
        return Err("untrusted or replaced target".into());
    }
    Ok(())
}
pub mod demo;

pub fn consent(question: &str) -> Option<String> {
    use windows::Win32::UI::WindowsAndMessaging::*;
    use windows::core::{HSTRING, w};
    let disclosure = question.split("Press Enter").next()?;
    let message = HSTRING::from(format!(
        "{disclosure}\nAllow sharing this app for this session?"
    ));
    // SAFETY: fixed dialog flags, live UTF-16 buffers, synchronous call.
    let answer = unsafe {
        MessageBoxW(
            None,
            &message,
            w!("Freefall · Screen sharing"),
            MB_YESNO | MB_DEFBUTTON2 | MB_ICONQUESTION,
        )
    };
    Some(if answer == IDYES { "yes" } else { "no" }.into())
}
