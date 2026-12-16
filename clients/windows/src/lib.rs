//! Freefall client for Windows.
//!
//! The session, protocol, safety and privacy rules come from
//! `freefall-client-core`. This crate adds the Windows backends:
//!
//! - process identity ([`proc`]): pid plus creation time (GetProcessTimes),
//!   so a reused pid never passes as the bound target. Built.
//! - windows ([`wnd`]): visible, uncloaked top-level windows with their
//!   owning app instance; Store apps are attributed to their own process, not
//!   ApplicationFrameHost. Physical pixels, per-monitor DPI aware. Built.
//! - accessibility ([`uia`], `uia_win`): UI Automation, scoped to the
//!   target's windows; password fields are never read. Background-mode
//!   actions through UIA patterns (Invoke, Toggle, SelectionItem,
//!   ExpandCollapse, Value, Focus), without the pointer. Built.
//! - capture ([`capture`]): full-screen pixels from the selected monitor via
//!   Win32 GDI; Private mode uses PrintWindow for bound-process windows and
//!   composites their allowed rectangles on black. A failed or stale target
//!   render produces no private frame.
//! - input ([`input`]): tagged SendInput records in Drive mode, with a fresh
//!   pid plus creation-time check for a private target before each batch.
//!   Background mode remains UI Automation only.
//!
//! `freefall-windows --fake` remains available for a no-capture protocol run.
//! `freefall-windows windows` and `freefall-windows elements <app>` inspect
//! the native process and accessibility backends.

pub mod diag;
pub mod keys;
pub mod proc;
#[cfg(windows)]
pub mod capture;
#[cfg(windows)]
pub mod input;
#[cfg(windows)]
pub mod monitor;
pub mod uia;
#[cfg(windows)]
pub mod uia_win;
pub mod wnd;

use freefall_client_core::backend::Backends;

pub const CLIENT_NAME: &str = "freefall-windows/0.1";

/// Connect the real Windows capture, accessibility, input and process
/// backends to the shared session protocol.
pub fn real_backends() -> Result<Backends, String> {
    #[cfg(windows)]
    {
        wnd::dpi_aware();
        Ok(Backends {
            capture: Box::new(capture::WindowsCapture::new()?),
            ax: Box::new(uia_win::UiaAccessibility::new()?),
            input: Box::new(input::WindowsInput::monitored()?),
            probe: Box::new(proc::WinProbe),
        })
    }
    #[cfg(not(windows))]
    {
        Err("the real Windows backends run on Windows; use --fake for a protocol-only run".into())
    }
}
