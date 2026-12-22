//! `freefall-linux --check`: which modes this session can run, and why the
//! others can not. The probing is in `lib.rs` (Linux only); the rules here are
//! pure.

use freefall_client_core::protocol::Mode;

use crate::display::DisplayServer;

/// What the session offers. Each part is `Ok(what)` or `Err(why not)`.
pub struct Facts {
    pub server: DisplayServer,
    /// Full-screen capture (the X11 root window, or the ScreenCast portal and PipeWire).
    pub capture: Result<String, String>,
    /// Capture of one app's windows, which Background mode needs (`--private`).
    pub private_capture: Result<String, String>,
    /// A way for the user to stop the agent (XInput2, or the GlobalShortcuts portal).
    pub stop: Result<String, String>,
    /// The AT-SPI bus, which Background mode acts through.
    pub accessibility: Result<String, String>,
    /// Real pointer and keyboard input (XTest, or the RemoteDesktop portal).
    pub drive_input: Result<String, String>,
}

pub const NO_SESSION: &str = "no graphical session (DISPLAY or WAYLAND_DISPLAY is not set)";
pub const DRIVE_REFUSED: &str = "this client refuses drive mode until the app's consent flow exists";

pub const MODES: [Mode; 4] = [Mode::DryRun, Mode::Guide, Mode::Background, Mode::Drive];

/// The accessibility line. GTK 3 apps that start with `NO_AT_BRIDGE=1`
/// (Omarchy sets it for the whole session) expose no tree to AT-SPI.
pub fn accessibility(no_bridge: bool) -> String {
    match no_bridge {
        false => "AT-SPI bus".into(),
        true => "AT-SPI bus; NO_AT_BRIDGE=1 is set, so GTK 3 apps started from this session show no \
                 accessibility tree (start the app with NO_AT_BRIDGE=0)"
            .into(),
    }
}

/// Why `mode` can not run here; empty when it can.
pub fn why_not(mode: Mode, f: &Facts) -> Vec<String> {
    if f.server == DisplayServer::None {
        return vec![NO_SESSION.into()];
    }
    let mut why = Vec::new();
    if mode == Mode::Drive {
        why.push(DRIVE_REFUSED.to_string());
    }
    let mut need = |part: &Result<String, String>| {
        if let Err(e) = part
            && !why.contains(e)
        {
            why.push(e.clone());
        }
    };
    need(&f.capture);
    match mode {
        Mode::DryRun | Mode::Guide => {}
        Mode::Background => {
            need(&f.private_capture);
            need(&f.stop);
            need(&f.accessibility);
        }
        Mode::Drive => {
            need(&f.stop);
            need(&f.drive_input);
        }
    }
    why
}

/// The lines `--check` prints: what was found, then one line per mode.
pub fn report(f: &Facts) -> Vec<String> {
    let server = match f.server {
        DisplayServer::X11 => "x11",
        DisplayServer::Wayland => "wayland",
        DisplayServer::None => "none",
    };
    let part = |name: &str, r: &Result<String, String>| match r {
        Ok(what) => format!("{name}: {what}"),
        Err(why) => format!("{name}: no ({why})"),
    };
    let mut lines = vec![
        format!("display: {server}"),
        part("screen capture", &f.capture),
        part("app window capture", &f.private_capture),
        part("stop", &f.stop),
        part("accessibility", &f.accessibility),
        part("drive input", &f.drive_input),
    ];
    for mode in MODES {
        let why = why_not(mode, f);
        lines.push(match (mode, why.is_empty()) {
            (Mode::Background, true) => "background: works, with --private APP".into(),
            (_, true) => format!("{}: works", mode.as_str()),
            (_, false) => format!("{}: no: {}", mode.as_str(), why.join("; ")),
        });
    }
    lines
}

#[cfg(test)]
mod tests {
    use super::*;

    fn wayland() -> Facts {
        Facts {
            server: DisplayServer::Wayland,
            capture: Ok("ScreenCast portal v6, PipeWire".into()),
            private_capture: Ok("ScreenCast window source".into()),
            stop: Ok("GlobalShortcuts portal v1".into()),
            accessibility: Ok("AT-SPI bus".into()),
            drive_input: Err("the desktop portal has no RemoteDesktop interface".into()),
        }
    }

    #[test]
    fn modes_follow_what_the_session_offers() {
        let f = wayland();
        assert!(why_not(Mode::DryRun, &f).is_empty());
        assert!(why_not(Mode::Guide, &f).is_empty());
        assert!(why_not(Mode::Background, &f).is_empty());
        assert_eq!(
            why_not(Mode::Drive, &f),
            [DRIVE_REFUSED, "the desktop portal has no RemoteDesktop interface"]
        );

        let f = Facts {
            stop: Err("no stop".into()),
            accessibility: Err("no bus".into()),
            ..wayland()
        };
        assert!(why_not(Mode::DryRun, &f).is_empty());
        assert_eq!(why_not(Mode::Background, &f), ["no stop", "no bus"]);

        let f = Facts {
            private_capture: Err("no Composite".into()),
            ..wayland()
        };
        assert!(why_not(Mode::Guide, &f).is_empty());
        assert_eq!(why_not(Mode::Background, &f), ["no Composite"]);

        // One cause (a display that does not open) is named once.
        let same = || Err::<String, String>("no display".into());
        let f = Facts {
            capture: same(),
            private_capture: same(),
            stop: same(),
            drive_input: same(),
            ..wayland()
        };
        assert_eq!(why_not(Mode::Background, &f), ["no display"]);
        assert_eq!(why_not(Mode::Drive, &f), [DRIVE_REFUSED, "no display"]);

        let f = Facts {
            capture: Err("no capture".into()),
            ..wayland()
        };
        for mode in MODES {
            assert!(why_not(mode, &f).contains(&"no capture".to_string()));
        }

        let f = Facts {
            server: DisplayServer::None,
            ..wayland()
        };
        for mode in MODES {
            assert_eq!(why_not(mode, &f), [NO_SESSION]);
        }
    }

    #[test]
    fn the_accessibility_line_warns_about_no_at_bridge() {
        assert_eq!(accessibility(false), "AT-SPI bus");
        assert!(accessibility(true).contains("NO_AT_BRIDGE=0"));
    }

    #[test]
    fn the_report_names_every_part_and_mode() {
        let lines = report(&wayland());
        assert_eq!(
            lines,
            [
                "display: wayland",
                "screen capture: ScreenCast portal v6, PipeWire",
                "app window capture: ScreenCast window source",
                "stop: GlobalShortcuts portal v1",
                "accessibility: AT-SPI bus",
                "drive input: no (the desktop portal has no RemoteDesktop interface)",
                "dry-run: works",
                "guide: works",
                "background: works, with --private APP",
                &format!("drive: no: {DRIVE_REFUSED}; the desktop portal has no RemoteDesktop interface"),
            ]
        );
    }
}
