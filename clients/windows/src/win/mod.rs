//! The real Windows backends. Compiled on Windows only; every decision they
//! make lives in the OS-neutral modules next to this one, tested on any OS.

pub mod ax;
#[rustfmt::skip]
pub mod audio;
#[rustfmt::skip]
pub mod brain;
pub mod capture;
pub mod clipboard;
pub mod desktop;
pub mod diagnose;
pub mod dom;
pub mod input;
pub mod jpeg;
pub mod monitor;
pub mod notesmodel;
pub mod ocr;
pub mod overlay;
pub mod probe;
pub mod speech;
pub mod speechmodel;
#[rustfmt::skip]
pub mod tray;
pub mod update;
pub mod web;

use freefall_client_core::backend::Backends;
use freefall_client_core::privacy::TargetBinding;
use windows::Win32::System::Com::{COINIT_APARTMENTTHREADED, COINIT_MULTITHREADED, CoInitializeEx};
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

/// Once per process, on the tray thread (the windows' UI thread): the same
/// per-monitor DPI awareness, and a single-threaded COM apartment, which
/// WebView2 requires.
pub fn init_ui() -> Result<(), String> {
    // SAFETY: process-wide DPI setting and this thread's COM apartment,
    // called before the tray window class or any web view is created.
    unsafe {
        let _ = SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
        let hr = CoInitializeEx(None, COINIT_APARTMENTTHREADED);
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

/// Capture, UI Automation, local screen OCR (Windows.Media.Ocr, only when
/// the user turns it on), Set-of-Mark markers, input, the process probe, the
/// desktop (apps and folders, the pointer, the frontmost app and the
/// clipboard), the overlay (drawings, the companion and Guide's pointer),
/// spoken replies (the on-device or cloud voice) and push-to-talk capture.
/// `target` is the bound instance in Private mode; None for full screen.
/// `background` is background mode (no pointer moves, no focus changes).
/// `web_dom` is the opt-in browser and Electron perception path (the bound
/// page's DOM).
pub fn backends(
    target: Option<TargetBinding>,
    exclude: Vec<String>,
    background: bool,
    web_dom: bool,
) -> Result<Backends, String> {
    Ok(Backends {
        capture: Box::new(capture::WinCapture::new(target, exclude)?),
        ax: Box::new(ax::WinAx::new(background, web_dom)?),
        ocr: Box::new(ocr::WinOcr::new()),
        markers: Box::new(ocr::WinMarkers::new()?),
        input: Box::new(input::WinInput::default()),
        probe: Box::new(probe::WinProbe),
        desktop: Box::new(desktop::WinDesktop),
        clipboard: Box::new(clipboard::WinClipboard),
        overlay: Box::new(overlay::WinOverlay::default()),
        speech: Box::new(speech::WinSpeech::new()),
        audio: Box::new(audio::WinAudioInput::default()),
        audio_out: Box::new(audio::WinAudioOutput::default()),
    })
}
