//! `open "Safari"`: the desktop's own opener resolves the name (an app, a
//! folder, a web address), the same way the app menu does.

use std::process::Command;

use freefall_client_core::backend::Launcher;

pub struct DesktopOpen;

impl Launcher for DesktopOpen {
    fn open(&mut self, target: &str) -> Result<&'static str, String> {
        // xdg-open hands the name to the session's opener and exits; waiting
        // for it is what tells us the name was not found (the brain turns
        // that into "use the exact app name").
        let status = Command::new("xdg-open")
            .arg(target)
            .status()
            .map_err(|e| format!("open_not_found: {target} ({e})"))?;
        if !status.success() {
            return Err(format!("open_not_found: {target} (xdg-open exited {status})"));
        }
        Ok("xdg-open")
    }
}
