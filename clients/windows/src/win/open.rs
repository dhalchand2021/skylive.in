//! `open "Notepad"`: the shell resolves the name, as the Run box does, so an
//! app on PATH or a folder opens the way the user expects.

use freefall_client_core::backend::Launcher;
use windows::Win32::UI::Shell::ShellExecuteW;
use windows::Win32::UI::WindowsAndMessaging::SW_SHOWNORMAL;
use windows::core::{PCWSTR, w};

pub struct ShellOpen;

impl Launcher for ShellOpen {
    fn open(&mut self, target: &str) -> Result<&'static str, String> {
        let file: Vec<u16> = target.encode_utf16().chain(std::iter::once(0)).collect();
        // SAFETY: `file` is a NUL-terminated UTF-16 string that outlives the
        // call; the shell copies what it needs before returning.
        let r = unsafe {
            ShellExecuteW(
                None,
                w!("open"),
                PCWSTR(file.as_ptr()),
                PCWSTR::null(),
                PCWSTR::null(),
                SW_SHOWNORMAL,
            )
        };
        // ShellExecuteW returns a value above 32 on success (an HINSTANCE or
        // the SE_ERR_* code below it).
        let code = r.0 as isize;
        if code <= 32 {
            return Err(format!("open_not_found: {target} (shell error {code})"));
        }
        Ok("shell")
    }
}
