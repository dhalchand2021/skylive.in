//! Background mode for raw lines (click X Y, type, press): window messages
//! posted to the bound target only, pure. The user's pointer never moves and
//! nothing goes to the foreground app: each message is posted to a window
//! the real backend has checked belongs to the target instance (the window
//! under the point for mouse messages, the target's focused window for keys).
//!
//! Element lines (press #N, type #N, focus #N) do not come here: they go
//! through UI Automation patterns ([`crate::uia`]), which is the preferred
//! path. Posted messages do not change the keyboard state, so shortcuts with
//! modifiers (ctrl+s) are refused here: they need drive mode.

use freefall_client_core::lines::Button;
use freefall_client_core::plan::PlannedEvent;

use crate::keys::{self, Vk};
use crate::winlist;

/// Opt-in env var (`1`, `true`, `yes`, `on`) that makes Background mode refuse
/// input to recognized terminal apps unless the target is frontmost with an
/// on-screen window (#2234). Focus is never stolen.
pub const GUARD_TERMINALS_ENV: &str = "FREEFALL_BG_GUARD_TERMINALS";

/// Opt-in comma-separated executable names (with or without `.exe`) that
/// Background mode refuses input to unless frontmost with an on-screen window
/// (#2234).
pub const GUARD_APPS_ENV: &str = "FREEFALL_BG_GUARD_APPS";

/// Recognized Windows terminal and console host executables for
/// [`GUARD_TERMINALS_ENV`].
pub const TERMINAL_EXES: [&str; 10] = [
    "WindowsTerminal",
    "conhost",
    "cmd",
    "powershell",
    "pwsh",
    "OpenConsole",
    "alacritty",
    "wezterm-gui",
    "mintty",
    "kitty",
];

/// Returns true when an env value enables [`GUARD_TERMINALS_ENV`].
pub fn parse_guard_flag(raw: Option<&str>) -> bool {
    raw.is_some_and(|s| matches!(s.trim().to_ascii_lowercase().as_str(), "1" | "true" | "yes" | "on"))
}

/// Parses comma-separated executable names from [`GUARD_APPS_ENV`].
pub fn parse_guard_apps(raw: Option<&str>) -> Vec<String> {
    raw.map(|s| {
        s.split(',')
            .map(str::trim)
            .filter(|name| !name.is_empty())
            .map(str::to_string)
            .collect()
    })
    .unwrap_or_default()
}

/// Returns whether `image_path` matches a guarded terminal (when enabled) or a
/// user-specified executable name.
pub fn is_guarded_app(image_path: &str, guard_terminals: bool, extra_apps: &[String]) -> bool {
    (guard_terminals && TERMINAL_EXES.iter().any(|t| winlist::exe_matches(image_path, t)))
        || extra_apps.iter().any(|a| winlist::exe_matches(image_path, a))
}

/// Checks whether Background mode may post to a target without stealing focus
/// (#2234). Unguarded apps always pass; guarded apps must be both frontmost
/// and have an on-screen window.
pub fn guard_frontmost_visible(guarded: bool, is_frontmost: bool, has_on_screen_window: bool) -> Result<(), String> {
    if !guarded || (is_frontmost && has_on_screen_window) {
        return Ok(());
    }
    Err(
        "off_target_window: guarded app is not frontmost with an on-screen window; \
         bring it to the front to allow input"
            .into(),
    )
}

fn mouse_button_down(msg: u32) -> Option<(u32, usize)> {
    match msg {
        WM_LBUTTONDOWN => Some((WM_LBUTTONUP, MK_LBUTTON)),
        WM_RBUTTONDOWN => Some((WM_RBUTTONUP, MK_RBUTTON)),
        WM_MBUTTONDOWN => Some((WM_MBUTTONUP, MK_MBUTTON)),
        _ => None,
    }
}

fn mouse_button_up(msg: u32) -> Option<usize> {
    match msg {
        WM_LBUTTONUP => Some(MK_LBUTTON),
        WM_RBUTTONUP => Some(MK_RBUTTON),
        WM_MBUTTONUP => Some(MK_MBUTTON),
        _ => None,
    }
}

fn flush_held_inputs<F>(held_buttons: &mut Vec<(u32, usize, f64, f64)>, held_keys: &mut Vec<u16>, post_one: &mut F)
where
    F: FnMut(&Msg) -> Result<(), String>,
{
    for vk in held_keys.drain(..).rev() {
        let _ = post_one(&Msg::Key { msg: WM_KEYUP, vk });
    }
    let mut mask = held_buttons.iter().fold(0usize, |acc, (_, mk, _, _)| acc | mk);
    for (up_msg, mk, x, y) in held_buttons.drain(..).rev() {
        mask &= !mk;
        let _ = post_one(&Msg::Mouse {
            msg: up_msg,
            x,
            y,
            wparam: mask,
        });
    }
}

/// Runs `post_one` over `msgs`, checking the frontmost+visible guard before
/// every non-sleep message when `guarded` is true.
///
/// If focus or visibility is lost between a paired down and up event, the
/// matching up event is allowed to finish (and any other inputs pressed during
/// this call are released in reverse order) before returning
/// `off_target_window`, so no button or key is left stuck down (#2234).
pub fn post_with_guard<F>(
    msgs: &[Msg],
    guarded: bool,
    mut check: impl FnMut() -> (bool, bool),
    mut post_one: F,
) -> Result<(), String>
where
    F: FnMut(&Msg) -> Result<(), String>,
{
    let mut held_buttons: Vec<(u32, usize, f64, f64)> = Vec::new();
    let mut held_keys: Vec<u16> = Vec::new();
    for m in msgs {
        if guarded && !matches!(m, Msg::Sleep { .. }) {
            let (frontmost, on_screen) = check();
            if let Err(err) = guard_frontmost_visible(true, frontmost, on_screen) {
                let matching_up = match *m {
                    Msg::Mouse { msg, .. } => {
                        mouse_button_up(msg).is_some_and(|mk| held_buttons.iter().any(|(_, b, _, _)| *b == mk))
                    }
                    Msg::Key { msg: WM_KEYUP, vk } => held_keys.contains(&vk),
                    _ => false,
                };
                if matching_up {
                    let _ = post_one(m);
                    match *m {
                        Msg::Mouse { msg, .. } => {
                            if let Some(mk) = mouse_button_up(msg) {
                                held_buttons.retain(|(_, b, _, _)| *b != mk);
                            }
                        }
                        Msg::Key { msg: WM_KEYUP, vk } => held_keys.retain(|&k| k != vk),
                        _ => {}
                    }
                }
                flush_held_inputs(&mut held_buttons, &mut held_keys, &mut post_one);
                return Err(err);
            }
        }
        post_one(m)?;
        match *m {
            Msg::Mouse { msg, x, y, .. } => {
                if let Some((up_msg, mk)) = mouse_button_down(msg) {
                    held_buttons.retain(|(_, b, _, _)| *b != mk);
                    held_buttons.push((up_msg, mk, x, y));
                } else if let Some(mk) = mouse_button_up(msg) {
                    held_buttons.retain(|(_, b, _, _)| *b != mk);
                }
            }
            Msg::Key { msg: WM_KEYDOWN, vk } => {
                if !held_keys.contains(&vk) {
                    held_keys.push(vk);
                }
            }
            Msg::Key { msg: WM_KEYUP, vk } => {
                held_keys.retain(|&k| k != vk);
            }
            _ => {}
        }
    }
    Ok(())
}

pub const WM_KEYDOWN: u32 = 0x0100;
pub const WM_KEYUP: u32 = 0x0101;
pub const WM_CHAR: u32 = 0x0102;
pub const WM_LBUTTONDOWN: u32 = 0x0201;
pub const WM_LBUTTONUP: u32 = 0x0202;
pub const WM_RBUTTONDOWN: u32 = 0x0204;
pub const WM_RBUTTONUP: u32 = 0x0205;
pub const WM_MBUTTONDOWN: u32 = 0x0207;
pub const WM_MBUTTONUP: u32 = 0x0208;
pub const WM_MOUSEWHEEL: u32 = 0x020A;
pub const WM_MOUSEHWHEEL: u32 = 0x020E;
pub const MK_LBUTTON: usize = 0x0001;
pub const MK_RBUTTON: usize = 0x0002;
pub const MK_MBUTTON: usize = 0x0010;

/// One message to post. Mouse messages carry the global point; the backend
/// finds the window under it, checks its owner and converts to client
/// coordinates (wheel messages keep screen coordinates, as Windows does).
#[derive(Debug, Clone, PartialEq)]
pub enum Msg {
    Mouse { msg: u32, x: f64, y: f64, wparam: usize },
    Wheel { msg: u32, x: f64, y: f64, delta: i16 },
    Key { msg: u32, vk: u16 },
    Char { unit: u16 },
    Sleep { ms: u64 },
}

fn button_msgs(b: Button) -> (u32, u32, usize) {
    match b {
        Button::Left => (WM_LBUTTONDOWN, WM_LBUTTONUP, MK_LBUTTON),
        Button::Right => (WM_RBUTTONDOWN, WM_RBUTTONUP, MK_RBUTTON),
        Button::Middle => (WM_MBUTTONDOWN, WM_MBUTTONUP, MK_MBUTTON),
    }
}

const MODIFIER_NAMES: [&str; 12] = [
    "cmd",
    "win",
    "rightcmd",
    "shift",
    "rightshift",
    "control",
    "ctrl",
    "rightcontrol",
    "option",
    "alt",
    "rightoption",
    "fn",
];

/// The messages for planned events. Mouse events need a point first (every
/// planned click starts with a move); modifier keys are refused.
pub fn messages(events: &[PlannedEvent]) -> Result<Vec<Msg>, String> {
    let mut out = Vec::new();
    let mut at: Option<(f64, f64)> = None;
    let mut buttons = 0usize;
    for e in events {
        match e {
            PlannedEvent::MouseMove { x, y } => at = Some((*x, *y)),
            PlannedEvent::MouseDown { button } | PlannedEvent::MouseUp { button } => {
                let (x, y) = at.ok_or("bad_command: no point for the click")?;
                let (down, up, mk) = button_msgs(*button);
                let msg = if matches!(e, PlannedEvent::MouseDown { .. }) {
                    buttons |= mk;
                    down
                } else {
                    buttons &= !mk;
                    up
                };
                out.push(Msg::Mouse {
                    msg,
                    x,
                    y,
                    wparam: buttons,
                });
            }
            PlannedEvent::Scroll { dx, dy } => {
                let (x, y) = at.ok_or("bad_command: no point for the scroll")?;
                // Same units and signs as drive mode's SendInput records (keys::records).
                let (Some(up), Some(left)) = (keys::wheel_units(*dy), keys::wheel_units(*dx)) else {
                    return Err("scroll distance exceeds the Windows wheel range".into());
                };
                // i16::MIN has no positive twin: refused like any distance out of range.
                let right = left
                    .checked_neg()
                    .ok_or("scroll distance exceeds the Windows wheel range")?;
                for (msg, delta) in [(WM_MOUSEWHEEL, up), (WM_MOUSEHWHEEL, right)] {
                    if delta != 0 {
                        out.push(Msg::Wheel { msg, x, y, delta });
                    }
                }
            }
            PlannedEvent::KeyDown { key } | PlannedEvent::KeyUp { key } => {
                if MODIFIER_NAMES.contains(&key.to_ascii_lowercase().as_str()) {
                    return Err("bad_command: shortcuts with modifiers need drive mode on Windows".into());
                }
                let vk = match keys::virtual_key(key)? {
                    Vk::Code(vk) => vk,
                    Vk::NeedsLayout(c) => {
                        // A punctuation key in background: its character, typed.
                        if matches!(e, PlannedEvent::KeyDown { .. }) {
                            out.extend(
                                keys::utf16_units(&c.to_string())
                                    .into_iter()
                                    .map(|unit| Msg::Char { unit }),
                            );
                        }
                        continue;
                    }
                };
                let msg = if matches!(e, PlannedEvent::KeyDown { .. }) {
                    WM_KEYDOWN
                } else {
                    WM_KEYUP
                };
                out.push(Msg::Key { msg, vk });
            }
            PlannedEvent::Unicode { text } => {
                for piece in keys::typed(text) {
                    match piece {
                        keys::Typed::Key(vk) => {
                            out.push(Msg::Key { msg: WM_KEYDOWN, vk });
                            out.push(Msg::Key { msg: WM_KEYUP, vk });
                        }
                        keys::Typed::Unit(unit) => out.push(Msg::Char { unit }),
                    }
                }
            }
            PlannedEvent::Sleep { ms } => out.push(Msg::Sleep { ms: *ms }),
        }
    }
    Ok(out)
}

/// lParam of a WM_KEYDOWN or WM_KEYUP: repeat count 1, the scan code, and
/// for key up the previous-state and transition bits.
pub fn key_lparam(msg: u32, scan: u32, extended: bool) -> isize {
    let mut l = 1u32 | ((scan & 0xFF) << 16);
    if extended {
        l |= 1 << 24;
    }
    if msg == WM_KEYUP {
        l |= (1 << 30) | (1 << 31);
    }
    l as i32 as isize
}

/// lParam with a point: x in the low word, y in the high word, both signed.
pub fn point_lparam(x: i32, y: i32) -> isize {
    (((y as u16 as u32) << 16) | (x as u16 as u32)) as i32 as isize
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_click_is_down_and_up_at_the_planned_point() {
        let ev = [
            PlannedEvent::MouseMove { x: 120.5, y: 40.5 },
            PlannedEvent::MouseDown { button: Button::Left },
            PlannedEvent::MouseUp { button: Button::Left },
        ];
        assert_eq!(
            messages(&ev).unwrap(),
            vec![
                Msg::Mouse {
                    msg: WM_LBUTTONDOWN,
                    x: 120.5,
                    y: 40.5,
                    wparam: MK_LBUTTON
                },
                Msg::Mouse {
                    msg: WM_LBUTTONUP,
                    x: 120.5,
                    y: 40.5,
                    wparam: 0
                },
            ]
        );
        assert!(
            messages(&[PlannedEvent::MouseDown { button: Button::Left }]).is_err(),
            "no point"
        );
    }

    #[test]
    fn text_is_chars_and_named_keys_are_key_messages() {
        let ev = [
            PlannedEvent::Unicode { text: "é😀".into() },
            PlannedEvent::KeyDown { key: "return".into() },
            PlannedEvent::KeyUp { key: "return".into() },
            PlannedEvent::KeyDown { key: ";".into() },
            PlannedEvent::KeyUp { key: ";".into() },
        ];
        let m = messages(&ev).unwrap();
        assert_eq!(m.len(), 3 + 2 + 1);
        assert_eq!(
            m[3],
            Msg::Key {
                msg: WM_KEYDOWN,
                vk: 0x0D
            }
        );
        assert_eq!(m[5], Msg::Char { unit: ';' as u16 });
    }

    #[test]
    fn modifier_shortcuts_are_refused_in_background() {
        let ev = [
            PlannedEvent::KeyDown { key: "control".into() },
            PlannedEvent::KeyDown { key: "s".into() },
        ];
        assert!(messages(&ev).unwrap_err().contains("drive mode"));
    }

    #[test]
    fn wheel_deltas_match_drive_mode() {
        let ev = [
            PlannedEvent::MouseMove { x: 1.0, y: 2.0 },
            PlannedEvent::Scroll { dx: -1, dy: -2 },
        ];
        // Lines, positive up and left: 2 lines down, 1 line right.
        assert_eq!(
            messages(&ev).unwrap(),
            vec![
                Msg::Wheel {
                    msg: WM_MOUSEWHEEL,
                    x: 1.0,
                    y: 2.0,
                    delta: -80
                },
                Msg::Wheel {
                    msg: WM_MOUSEHWHEEL,
                    x: 1.0,
                    y: 2.0,
                    delta: 40
                },
            ]
        );
        // The same numbers drive mode sends through SendInput.
        let drive = keys::records(&ev, [0, 0, 100, 100]).unwrap();
        assert_eq!(
            drive[1],
            keys::Record::Mouse {
                dx: 0,
                dy: 0,
                data: -80,
                flags: keys::MOUSEEVENTF_WHEEL
            }
        );
        assert_eq!(
            drive[2],
            keys::Record::Mouse {
                dx: 0,
                dy: 0,
                data: 40,
                flags: keys::MOUSEEVENTF_HWHEEL
            }
        );
    }

    #[test]
    fn lparams_pack_like_win32() {
        assert_eq!(point_lparam(10, 20), 0x0014_000A);
        assert_eq!(point_lparam(-1, 0), 0x0000_FFFF);
        assert_eq!(key_lparam(WM_KEYDOWN, 0x1C, false), 0x001C_0001);
        assert_eq!(key_lparam(WM_KEYUP, 0x1C, false) as u32, 0xC01C_0001);
    }

    #[test]
    fn unicode_newlines_and_tabs_emit_key_messages() {
        let got = messages(&[PlannedEvent::Unicode {
            text: "a\r\nb\tc".into(),
        }])
        .unwrap();
        let key = |msg, vk| Msg::Key { msg, vk };
        assert_eq!(
            got,
            vec![
                Msg::Char { unit: b'a' as u16 },
                key(WM_KEYDOWN, keys::VK_RETURN),
                key(WM_KEYUP, keys::VK_RETURN),
                Msg::Char { unit: b'b' as u16 },
                key(WM_KEYDOWN, keys::VK_TAB),
                key(WM_KEYUP, keys::VK_TAB),
                Msg::Char { unit: b'c' as u16 },
            ]
        );
    }

    #[test]
    fn guard_config_matches_terminals_and_custom_apps() {
        assert!(parse_guard_flag(Some("1")));
        assert!(parse_guard_flag(Some(" True ")));
        assert!(parse_guard_flag(Some("yes")));
        assert!(parse_guard_flag(Some("on")));
        assert!(!parse_guard_flag(None));
        assert!(!parse_guard_flag(Some("0")));
        assert!(!parse_guard_flag(Some("false")));

        let extra = parse_guard_apps(Some(" Code.exe, , customterm "));
        assert_eq!(extra, vec!["Code.exe", "customterm"]);
        assert!(is_guarded_app(r"C:\Windows\System32\cmd.exe", true, &[]));
        assert!(is_guarded_app(r"C:\Program Files\PowerShell\7\pwsh.exe", true, &[]));
        assert!(!is_guarded_app(r"C:\Windows\System32\cmd.exe", false, &[]));
        assert!(is_guarded_app(r"C:\Apps\Code.exe", false, &extra));
        assert!(is_guarded_app(r"D:\bin\CUSTOMTERM.EXE", false, &extra));
        assert!(!is_guarded_app(r"C:\Windows\System32\notepad.exe", true, &extra));
    }

    #[test]
    fn post_with_guard_refuses_when_not_frontmost_or_hidden() {
        let msgs = [Msg::Char { unit: b'a' as u16 }, Msg::Char { unit: b'b' as u16 }];

        // Not visible/frontmost at the first check: posts 0 messages.
        let mut posted = 0usize;
        let err = post_with_guard(
            &msgs,
            true,
            || (false, true),
            |_| {
                posted += 1;
                Ok(())
            },
        )
        .unwrap_err();
        assert!(err.starts_with("off_target_window"));
        assert_eq!(posted, 0);

        // True then false: posts 1 message, then refuses the second.
        let mut checks = [true, false].into_iter();
        let mut posted = 0usize;
        let err = post_with_guard(
            &msgs,
            true,
            || {
                let ok = checks.next().unwrap_or(false);
                (ok, ok)
            },
            |_| {
                posted += 1;
                Ok(())
            },
        )
        .unwrap_err();
        assert!(err.starts_with("off_target_window"));
        assert_eq!(posted, 1);

        // True twice: posts both messages.
        let mut posted = 0usize;
        post_with_guard(
            &msgs,
            true,
            || (true, true),
            |_| {
                posted += 1;
                Ok(())
            },
        )
        .unwrap();
        assert_eq!(posted, 2);

        // Unguarded: never checks and posts both.
        let mut posted = 0usize;
        post_with_guard(
            &msgs,
            false,
            || panic!("unguarded must not check"),
            |_| {
                posted += 1;
                Ok(())
            },
        )
        .unwrap();
        assert_eq!(posted, 2);

        // Hidden window that remains foreground: posts 0 messages.
        let mut posted = 0usize;
        let err = post_with_guard(
            &msgs,
            true,
            || (true, false),
            |_| {
                posted += 1;
                Ok(())
            },
        )
        .unwrap_err();
        assert!(err.starts_with("off_target_window"));
        assert_eq!(posted, 0);
    }

    #[test]
    fn post_with_guard_finishes_paired_inputs_safely_when_focus_changes() {
        // 1. MouseDown -> focus lost before MouseUp -> MouseUp still posted, trailing Char skipped.
        let click_then_type = [
            Msg::Mouse {
                msg: WM_LBUTTONDOWN,
                x: 10.0,
                y: 20.0,
                wparam: MK_LBUTTON,
            },
            Msg::Mouse {
                msg: WM_LBUTTONUP,
                x: 10.0,
                y: 20.0,
                wparam: 0,
            },
            Msg::Char { unit: b'x' as u16 },
        ];
        let mut checks = [(true, true), (false, true)].into_iter();
        let mut posted = Vec::new();
        let err = post_with_guard(
            &click_then_type,
            true,
            || checks.next().unwrap_or((false, false)),
            |m| {
                posted.push(m.clone());
                Ok(())
            },
        )
        .unwrap_err();
        assert!(err.starts_with("off_target_window"));
        assert_eq!(posted, click_then_type[..2]);

        // 2. KeyDown -> window hidden (still foreground) before KeyUp -> KeyUp still posted.
        let key_pair = [
            Msg::Key {
                msg: WM_KEYDOWN,
                vk: keys::VK_RETURN,
            },
            Msg::Key {
                msg: WM_KEYUP,
                vk: keys::VK_RETURN,
            },
        ];
        let mut checks = [(true, true), (true, false)].into_iter();
        let mut posted = Vec::new();
        let err = post_with_guard(
            &key_pair,
            true,
            || checks.next().unwrap_or((false, false)),
            |m| {
                posted.push(m.clone());
                Ok(())
            },
        )
        .unwrap_err();
        assert!(err.starts_with("off_target_window"));
        assert_eq!(posted, key_pair);

        // 3. MouseDown -> focus lost before Char -> synthetic MouseUp flushed, Char not posted.
        let down_then_char = [
            Msg::Mouse {
                msg: WM_LBUTTONDOWN,
                x: 5.0,
                y: 6.0,
                wparam: MK_LBUTTON,
            },
            Msg::Char { unit: b'a' as u16 },
        ];
        let mut checks = [(true, true), (false, true)].into_iter();
        let mut posted = Vec::new();
        let err = post_with_guard(
            &down_then_char,
            true,
            || checks.next().unwrap_or((false, false)),
            |m| {
                posted.push(m.clone());
                Ok(())
            },
        )
        .unwrap_err();
        assert!(err.starts_with("off_target_window"));
        assert_eq!(
            posted,
            vec![
                Msg::Mouse {
                    msg: WM_LBUTTONDOWN,
                    x: 5.0,
                    y: 6.0,
                    wparam: MK_LBUTTON,
                },
                Msg::Mouse {
                    msg: WM_LBUTTONUP,
                    x: 5.0,
                    y: 6.0,
                    wparam: 0,
                },
            ]
        );
    }
}
