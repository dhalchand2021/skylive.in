//! The user's input, watched without consuming it, for the core runner's
//! `RunHooks.user_events`.
//!
//! X11: XInput2 raw events on the root window (every key, button and motion,
//! whatever window has focus). Events from an XTest device are the agent's
//! own (drive mode posts through XTest), so they carry `EVENT_TAG` and the
//! arbiter ignores them.
//!
//! Wayland: a client can not see global keys. The GlobalShortcuts portal
//! binds a stop shortcut the user confirms in the compositor; any activation
//! stops everything at once.
//!
//! The OS side runs on its own thread and sends here through a channel.

use std::sync::mpsc::{Receiver, Sender, TryRecvError, channel};
use std::time::Instant;

use freefall_client_core::safety::{EVENT_TAG, UserEvent, UserEventKind};

/// XInput2 raw event types (XI2.h).
pub const XI_RAW_KEY_PRESS: u16 = 13;
pub const XI_RAW_KEY_RELEASE: u16 = 14;
pub const XI_RAW_BUTTON_PRESS: u16 = 15;
pub const XI_RAW_BUTTON_RELEASE: u16 = 16;
pub const XI_RAW_MOTION: u16 = 17;

/// One raw XI2 event to a user event. `escape` are the keycodes that carry
/// the Escape keysym; `xtest` the XTest slave device ids.
pub fn from_raw(evtype: u16, detail: u32, sourceid: u16, escape: &[u32], xtest: &[u16], t: f64) -> Option<UserEvent> {
    let kind = match evtype {
        XI_RAW_KEY_PRESS => UserEventKind::KeyDown {
            escape: escape.contains(&detail),
        },
        XI_RAW_KEY_RELEASE => UserEventKind::KeyUp,
        XI_RAW_BUTTON_PRESS if (4..=7).contains(&detail) => UserEventKind::Scroll,
        XI_RAW_BUTTON_PRESS => UserEventKind::MouseDown,
        XI_RAW_BUTTON_RELEASE if (4..=7).contains(&detail) => return None,
        XI_RAW_BUTTON_RELEASE => UserEventKind::MouseUp,
        XI_RAW_MOTION => UserEventKind::MouseMove,
        _ => return None,
    };
    let tag = if xtest.contains(&sourceid) { EVENT_TAG } else { 0 };
    Some(UserEvent { kind, tag, t })
}

/// XTest devices are named "Virtual core XTEST pointer" / "... keyboard".
pub fn is_xtest_device(name: &str) -> bool {
    name.contains("XTEST")
}

/// Shortcut id bound through the GlobalShortcuts portal.
pub const STOP_SHORTCUT_ID: &str = "freefall-stop";
pub const STOP_SHORTCUT_TRIGGER: &str = "LOGO+Escape";

/// What the OS side sends to the session.
#[derive(Debug, Clone, PartialEq)]
pub enum Signal {
    /// A key, button or pointer event: Esc twice and user takeover are the
    /// core arbiter's call.
    User(UserEvent),
    /// The stop shortcut: stop everything at once.
    Stop,
}

pub fn shortcut_activated(id: &str) -> Option<Signal> {
    (id == STOP_SHORTCUT_ID).then_some(Signal::Stop)
}

/// The stop shortcut only counts when the compositor says which keys trigger
/// it (`trigger_description` from BindShortcuts): a binding the user never
/// confirmed, or one with no keys, is no way to stop the agent.
pub fn bound_trigger(shortcuts: &[(String, String)]) -> Result<String, String> {
    shortcuts
        .iter()
        .find(|(id, trigger)| id == STOP_SHORTCUT_ID && !trigger.trim().is_empty())
        .map(|(_, trigger)| trigger.trim().to_string())
        .ok_or_else(|| "the compositor bound no keys to the stop shortcut".into())
}

/// The app id Freefall registers with the portal before binding the stop
/// shortcut (public #906): GNOME refuses BindShortcuts from an unregistered
/// host app with "An app id is required". The portal accepts an id only when
/// a `.desktop` file of that basename is installed, so FREEFALL_APP_ID names
/// another one (for example the id a package manager gave the AppImage).
pub const DEFAULT_APP_ID: &str = "ai.freefall.app";

pub fn app_id(env: Option<String>) -> String {
    env.map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| DEFAULT_APP_ID.into())
}

/// Marks a desktop file the client wrote itself, so it may be rewritten when
/// the binary moves (an AppImage in another folder) and never a file a
/// package or the user installed.
pub const GENERATED_KEY: &str = "X-Freefall-Generated=true";

/// Where the client installs its own `<app id>.desktop` when none is found:
/// `$XDG_DATA_HOME/applications`, else `~/.local/share/applications`.
pub fn desktop_file_path(data_home: Option<String>, home: Option<String>, app_id: &str) -> Option<std::path::PathBuf> {
    let base = match data_home.filter(|d| std::path::Path::new(d).is_absolute()) {
        Some(d) => std::path::PathBuf::from(d),
        None => std::path::PathBuf::from(home.filter(|h| std::path::Path::new(h).is_absolute())?).join(".local/share"),
    };
    Some(base.join("applications").join(format!("{app_id}.desktop")))
}

/// A hidden desktop entry for the portal's app-id lookup. GLib only accepts
/// it when `Exec` names a program that exists, so it is this binary's
/// absolute path, quoted as the Desktop Entry spec says. A path with `%` is
/// refused: the spec's `%%` is expanded only at launch, and GLib checks that
/// `Exec` exists before that, so no such entry is ever found.
pub fn desktop_entry(exe: &str) -> Result<String, String> {
    if exe.contains('%') {
        return Err(format!(
            "this program's path {exe:?} contains '%', which GLib cannot find through a .desktop file: \
             move freefall-linux to a folder without '%' or set FREEFALL_APP_ID to the id of an installed .desktop file"
        ));
    }
    let mut quoted = String::from("\"");
    for c in exe.chars() {
        match c {
            '"' | '`' | '$' => {
                // `\\` in the file is one backslash after the string unescape,
                // which then escapes the reserved character in the quoted argument.
                quoted.push_str("\\\\");
                quoted.push(c);
            }
            // The backslash itself is escaped twice: `\\\\` in the file.
            '\\' => quoted.push_str("\\\\\\\\"),
            _ => quoted.push(c),
        }
    }
    quoted.push('"');
    Ok(format!(
        "[Desktop Entry]\nType=Application\nName=Freefall\n\
         Comment=Lets GNOME bind the Freefall stop shortcut (written by freefall-linux; safe to delete)\n\
         Exec={quoted}\nNoDisplay=true\nTerminal=true\n{GENERATED_KEY}\n"
    ))
}

/// Whether to write `entry` at a path whose current contents are `existing`:
/// only when there is no file yet, or the file is one the client wrote and
/// it is out of date. A package's or the user's own file is never touched.
pub fn should_write_desktop_file(existing: Option<&str>, entry: &str) -> bool {
    match existing {
        None => true,
        Some(old) => old != entry && old.lines().any(|l| l.trim() == GENERATED_KEY),
    }
}

/// GNOME's answer to Register when no desktop file of that id is installed.
pub fn is_missing_app_info(err: &str) -> bool {
    err.contains("App info not found")
}

/// Registering is best-effort: portals before xdg-desktop-portal 1.19 have
/// no Registry, and KDE and wlroots bind shortcuts without one. Only when
/// binding then fails does the registration error matter, so it is added
/// to the bind error instead of stopping the monitor on its own.
pub fn bind_error(err: String, app_id: &str, registered: &Result<(), String>) -> String {
    match registered {
        Ok(()) => err,
        Err(why) => format!(
            "{err}; registering the portal app id {app_id:?} failed ({why}): install {app_id}.desktop \
             or set FREEFALL_APP_ID to the id of an installed .desktop file"
        ),
    }
}

/// Two Escape presses at the same instant: the core arbiter's "Esc twice",
/// which stops everything. How a stop reaches the session through
/// `RunHooks.user_events`.
pub fn stop_events(t: f64) -> [UserEvent; 2] {
    let esc = UserEvent {
        kind: UserEventKind::KeyDown { escape: true },
        tag: 0,
        t,
    };
    [esc, esc]
}

/// The session's end of the monitor thread. A thread that dies (lost X
/// connection, portal closed) is reported as a stop: the user would
/// otherwise have no way to stop the agent.
#[derive(Debug)]
pub struct ChannelMonitor {
    rx: Receiver<Signal>,
    start: Instant,
    dead: bool,
    /// `idle()` keeps its own sender, so the channel never disconnects.
    _keep: Option<Sender<Signal>>,
}

impl ChannelMonitor {
    pub fn new() -> (ChannelMonitor, Sender<Signal>) {
        let (tx, rx) = channel();
        (
            ChannelMonitor {
                rx,
                start: Instant::now(),
                dead: false,
                _keep: None,
            },
            tx,
        )
    }

    /// A monitor with no OS side, for modes that post nothing (dry-run,
    /// Guide) when no real monitor could start: it never reports anything,
    /// in particular never a disconnect (which would read as a stop).
    pub fn idle() -> ChannelMonitor {
        let (tx, rx) = channel();
        ChannelMonitor {
            rx,
            start: Instant::now(),
            dead: false,
            _keep: Some(tx),
        }
    }

    /// Events since the last call, for `RunHooks.user_events`. Never blocks.
    pub fn drain(&mut self) -> Vec<UserEvent> {
        let mut out = Vec::new();
        loop {
            match self.rx.try_recv() {
                Ok(Signal::User(e)) => out.push(e),
                Ok(Signal::Stop) => out.extend(stop_events(self.start.elapsed().as_secs_f64())),
                Err(TryRecvError::Empty) => break,
                Err(TryRecvError::Disconnected) => {
                    if !self.dead {
                        self.dead = true;
                        out.extend(stop_events(self.start.elapsed().as_secs_f64()));
                    }
                    break;
                }
            }
        }
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_portal_app_id_defaults_and_can_be_overridden() {
        assert_eq!(app_id(None), DEFAULT_APP_ID);
        assert_eq!(app_id(Some("  ".into())), DEFAULT_APP_ID);
        assert_eq!(app_id(Some("io.example.Freefall".into())), "io.example.Freefall");
    }

    #[test]
    fn a_failed_registration_is_named_only_when_binding_fails() {
        // public #906: GNOME refuses BindShortcuts with "An app id is required".
        let bind = "An app id is required".to_string();
        assert_eq!(bind_error(bind.clone(), DEFAULT_APP_ID, &Ok(())), bind);
        let e = bind_error(bind, "ai.freefall.app", &Err("App info not found".into()));
        assert!(e.starts_with("An app id is required; registering"), "{e}");
        assert!(
            e.contains("ai.freefall.app.desktop") && e.contains("FREEFALL_APP_ID"),
            "{e}"
        );
    }
    #[test]
    fn the_desktop_file_goes_to_the_users_applications_folder() {
        let p = |d: Option<&str>, h: Option<&str>| {
            desktop_file_path(d.map(Into::into), h.map(Into::into), DEFAULT_APP_ID).map(|p| p.display().to_string())
        };
        assert_eq!(
            p(Some("/x/data"), Some("/home/u")).as_deref(),
            Some("/x/data/applications/ai.freefall.app.desktop")
        );
        assert_eq!(
            p(None, Some("/home/u")).as_deref(),
            Some("/home/u/.local/share/applications/ai.freefall.app.desktop")
        );
        // The spec ignores a relative XDG_DATA_HOME; no home at all: nowhere to write.
        assert_eq!(
            p(Some("rel"), Some("/home/u")).as_deref(),
            Some("/home/u/.local/share/applications/ai.freefall.app.desktop")
        );
        assert_eq!(p(None, None), None);
    }

    #[test]
    fn the_desktop_entry_runs_this_binary_and_stays_hidden() {
        let e = desktop_entry("/opt/Free Fall/freefall-linux").unwrap();
        assert!(e.starts_with("[Desktop Entry]\n"), "{e}");
        assert!(e.contains("\nExec=\"/opt/Free Fall/freefall-linux\"\n"), "{e}");
        assert!(e.contains("\nNoDisplay=true\n") && e.contains(GENERATED_KEY), "{e}");
        // Reserved characters inside the quotes; a backslash is four in the file.
        let e = desktop_entry("/a\"b$c`d\\e").unwrap();
        assert!(e.contains("Exec=\"/a\\\\\"b\\\\$c\\\\`d\\\\\\\\e\"\n"), "{e}");
        // GLib looks for `100%%` on disk, so a path with `%` gets no file.
        let err = desktop_entry("/opt/100% Complete/freefall-linux").unwrap_err();
        assert!(err.contains("'%'") && err.contains("FREEFALL_APP_ID"), "{err}");
    }

    #[test]
    fn only_a_missing_or_own_stale_desktop_file_is_written() {
        let entry = desktop_entry("/new/freefall-linux").unwrap();
        assert!(should_write_desktop_file(None, &entry));
        assert!(!should_write_desktop_file(Some(&entry), &entry), "up to date");
        let ours_old = desktop_entry("/old/freefall-linux").unwrap();
        assert!(should_write_desktop_file(Some(&ours_old), &entry), "the binary moved");
        let packaged = "[Desktop Entry]\nType=Application\nName=Freefall\nExec=freefall\n";
        assert!(
            !should_write_desktop_file(Some(packaged), &entry),
            "never a package's file"
        );
        assert!(is_missing_app_info(
            "portal: org.freedesktop.portal.Error.Failed: Could not register app ID: App info not found for 'ai.freefall.app'"
        ));
        assert!(!is_missing_app_info("An app id is required"));
    }

    use freefall_client_core::safety::{Decision, InputArbiter};

    #[test]
    fn raw_events_map_and_xtest_is_tagged() {
        let esc = [9];
        let key = from_raw(XI_RAW_KEY_PRESS, 9, 3, &esc, &[4, 5], 1.0).unwrap();
        assert_eq!((key.kind, key.tag), (UserEventKind::KeyDown { escape: true }, 0));
        let ours = from_raw(XI_RAW_KEY_PRESS, 9, 5, &esc, &[4, 5], 1.0).unwrap();
        assert_eq!(ours.tag, EVENT_TAG);
        assert_eq!(
            from_raw(XI_RAW_KEY_PRESS, 38, 3, &esc, &[], 1.0).unwrap().kind,
            UserEventKind::KeyDown { escape: false }
        );
        assert_eq!(
            from_raw(XI_RAW_BUTTON_PRESS, 4, 3, &esc, &[], 1.0).unwrap().kind,
            UserEventKind::Scroll
        );
        assert_eq!(from_raw(XI_RAW_BUTTON_RELEASE, 5, 3, &esc, &[], 1.0), None);
        assert_eq!(
            from_raw(XI_RAW_BUTTON_PRESS, 1, 3, &esc, &[], 1.0).unwrap().kind,
            UserEventKind::MouseDown
        );
        assert_eq!(
            from_raw(XI_RAW_MOTION, 0, 3, &esc, &[], 1.0).unwrap().kind,
            UserEventKind::MouseMove
        );
        assert_eq!(from_raw(2, 0, 3, &esc, &[], 1.0), None);
        assert!(is_xtest_device("Virtual core XTEST keyboard"));
        assert!(!is_xtest_device("AT Translated Set 2 keyboard"));
    }

    fn kills(events: &[UserEvent], arbiter: &mut InputArbiter) -> bool {
        events.iter().any(|e| arbiter.observe(*e, true) == Decision::KillAll)
    }

    #[test]
    fn a_stop_or_a_dead_thread_is_esc_twice_to_the_core() {
        let (mut m, tx) = ChannelMonitor::new();
        assert!(m.drain().is_empty());
        let user = from_raw(XI_RAW_KEY_PRESS, 38, 3, &[9], &[], 0.1).unwrap();
        tx.send(Signal::User(user)).unwrap();
        assert_eq!(m.drain(), vec![user]);
        // A single real Esc earlier does not change the outcome.
        let mut a = InputArbiter::new();
        assert!(!kills(
            &[UserEvent {
                kind: UserEventKind::KeyDown { escape: true },
                tag: 0,
                t: 99.0
            }],
            &mut a
        ));
        tx.send(shortcut_activated(STOP_SHORTCUT_ID).unwrap()).unwrap();
        assert!(kills(&m.drain(), &mut a), "the stop shortcut stops everything");
        assert_eq!(shortcut_activated("other"), None);
        drop(tx);
        assert!(
            kills(&m.drain(), &mut InputArbiter::new()),
            "a dead monitor stops everything"
        );
        assert!(m.drain().is_empty(), "reported once");
    }

    #[test]
    fn an_idle_monitor_never_reports_a_stop() {
        let mut m = ChannelMonitor::idle();
        for _ in 0..5 {
            assert!(m.drain().is_empty(), "no disconnect, no Esc twice");
        }
    }

    #[test]
    fn the_stop_shortcut_needs_keys_the_compositor_bound() {
        let s = |id: &str, t: &str| (id.to_string(), t.to_string());
        assert_eq!(
            bound_trigger(&[s(STOP_SHORTCUT_ID, "Super+Escape")]),
            Ok("Super+Escape".into())
        );
        assert!(bound_trigger(&[s(STOP_SHORTCUT_ID, "  ")]).is_err());
        assert!(bound_trigger(&[s("other", "Ctrl+Q")]).is_err());
        assert!(bound_trigger(&[]).is_err());
    }
}
