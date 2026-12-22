//! The Windows desktop: `open "name"` (ShellExecuteW), the pointer in global
//! points (GetCursorPos through the pointer's display scale) and the
//! frontmost app instance (`client.state`). The resolution rules are pure
//! and tested in [`crate::open`]; the pointer mapping in [`crate::pointer`].

use freefall_client_core::backend::{Desktop, OpenKind};
use freefall_client_core::draw::display_bounds;
use freefall_client_core::privacy::TargetBinding;
use windows::Win32::Foundation::POINT;
use windows::Win32::UI::Shell::ShellExecuteW;
use windows::Win32::UI::WindowsAndMessaging::{
    GetCursorPos, GetForegroundWindow, SW_SHOWNOACTIVATE, SW_SHOWNORMAL, WindowFromPoint,
};
use windows::core::PCWSTR;

use super::{capture, probe};
use crate::open::{self, OpenTarget};
use crate::pointer;

pub struct WinDesktop;

/// The user's profile folder (`USERPROFILE`): the home of the known folders.
fn home() -> Option<String> {
    std::env::var("USERPROFILE").ok().filter(|h| open::absolute(h))
}

/// Where an app name is looked up: the Windows folder, System32, then every
/// absolute folder of PATH (an executable named `<name>.exe`).
fn dirs() -> Vec<String> {
    let mut out = Vec::new();
    if let Ok(win) = std::env::var("WINDIR") {
        let win = win.trim().trim_end_matches('\\').to_string();
        if open::absolute(&win) {
            out.push(win.clone());
            out.push(format!("{win}\\System32"));
        }
    }
    if let Ok(path) = std::env::var("PATH") {
        for p in path.split(';') {
            let p = p.trim().trim_matches('"');
            if open::absolute(p) {
                out.push(p.trim_end_matches('\\').to_string());
            }
        }
    }
    out
}

fn is_folder(path: &str) -> bool {
    std::fs::metadata(path).map(|m| m.is_dir()).unwrap_or(false)
}

fn list(dir: &str) -> Vec<String> {
    let Ok(entries) = std::fs::read_dir(dir) else {
        return Vec::new();
    };
    entries
        .filter_map(|e| e.ok())
        .map(|e| e.file_name().to_string_lossy().into_owned())
        .collect()
}

/// The app or folder `name` means on this PC, if any.
pub fn resolve(name: &str) -> Option<OpenTarget> {
    open::resolve(name, &home()?, &dirs(), &is_folder, &list)
}

fn wide(text: &str) -> Vec<u16> {
    text.encode_utf16().chain(std::iter::once(0)).collect()
}

impl Desktop for WinDesktop {
    fn resolve_open(&self, name: &str) -> Option<OpenKind> {
        resolve(name).map(|t| t.kind())
    }

    fn open(&mut self, name: &str, activate: bool) -> Result<(), String> {
        let target = resolve(name).ok_or("open_failed")?;
        let verb = wide("open");
        let path = wide(target.path());
        let show = if activate { SW_SHOWNORMAL } else { SW_SHOWNOACTIVATE };
        // SAFETY: both strings are null-terminated and outlive the call.
        let r = unsafe {
            ShellExecuteW(
                None,
                PCWSTR(verb.as_ptr()),
                PCWSTR(path.as_ptr()),
                PCWSTR::null(),
                PCWSTR::null(),
                show,
            )
        };
        if r.0 as isize > 32 {
            Ok(())
        } else {
            Err(format!("open_failed: ShellExecuteW returned {}", r.0 as isize))
        }
    }

    fn pointer(&self) -> Option<[f64; 2]> {
        let mut p = POINT::default();
        // SAFETY: a plain read into our own POINT.
        unsafe { GetCursorPos(&mut p) }.ok()?;
        pointer::pointer_points(p.x as f64, p.y as f64, &capture::display_list())
    }

    fn frontmost(&self) -> Option<TargetBinding> {
        // SAFETY: plain queries on the foreground window (null yields pid 0).
        let (pid, _) = unsafe { probe::owner_of(GetForegroundWindow()) };
        probe::start_time(pid).map(|start_time| TargetBinding { pid, start_time })
    }

    fn app_name(&self, binding: TargetBinding) -> Option<String> {
        // The pid must still be the same process instance (pids are reused).
        (probe::start_time(binding.pid) == Some(binding.start_time))
            .then(|| probe::image_path(binding.pid))
            .flatten()
            .and_then(|p| crate::winlist::image_app_name(&p))
    }

    fn target_at(&self, point: [f64; 2]) -> Option<TargetBinding> {
        // A global point to the physical pixel of the display that shows it;
        // the topmost window there names the app whose password fields must
        // stay clear of drawings.
        let displays = capture::display_list();
        let display = displays.iter().find(|d| display_bounds(d).contains(point))?;
        let px = POINT {
            x: (point[0] * display.scale).floor() as i32,
            y: (point[1] * display.scale).floor() as i32,
        };
        // SAFETY: a plain query; the window is only read for its owner.
        let (pid, _) = unsafe { probe::owner_of(WindowFromPoint(px)) };
        probe::start_time(pid).map(|start_time| TargetBinding { pid, start_time })
    }
}
