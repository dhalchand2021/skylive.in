//! `freefall-tray`: Freefall in the Windows notification area. The talk
//! shortcut (Ctrl+Shift+Space) or the tray icon opens the Ask window; each
//! request runs one session with the real backends. See `tray.rs`.
// A GUI app: no console window on Windows.
#![cfg_attr(windows, windows_subsystem = "windows")]

#[cfg(windows)]
fn main() {
    std::process::exit(freefall_windows::win::tray::run());
}

#[cfg(not(windows))]
fn main() {
    eprintln!("freefall-tray runs on Windows only; try freefall-windows --fake here");
    std::process::exit(2);
}
