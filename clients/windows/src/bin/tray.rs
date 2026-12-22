#![cfg_attr(all(windows, not(test)), windows_subsystem = "windows")]

fn main() {
    #[cfg(windows)]
    {
        std::process::exit(freefall_windows::win::tray::run());
    }
    #[cfg(not(windows))]
    {
        eprintln!("freefall-tray runs on Windows only");
    }
}
