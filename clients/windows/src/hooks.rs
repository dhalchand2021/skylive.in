//! Low-level keyboard and mouse hook data to the core's user events, pure.
//! The real monitor (`win::monitor`) installs WH_KEYBOARD_LL and WH_MOUSE_LL
//! on a thread of its own, never swallows an event (always CallNextHookEx),
//! and feeds these to the session: Esc twice stops everything, other user
//! input while the agent works takes over.
//!
//! The agent's own SendInput records carry `EVENT_TAG` in dwExtraInfo, so the
//! arbiter ignores them. Input injected by any other program has another tag
//! and counts as the user's, which is the safe side. Background mode posts
//! window messages that never pass through these hooks.

use freefall_client_core::safety::{UserEvent, UserEventKind};

use crate::tray::Shortcut;

pub const WM_KEYDOWN: u32 = 0x0100;
pub const WM_KEYUP: u32 = 0x0101;
pub const WM_SYSKEYDOWN: u32 = 0x0104;
pub const WM_SYSKEYUP: u32 = 0x0105;
pub const WM_MOUSEMOVE: u32 = 0x0200;
pub const WM_LBUTTONDOWN: u32 = 0x0201;
pub const WM_LBUTTONUP: u32 = 0x0202;
pub const WM_RBUTTONDOWN: u32 = 0x0204;
pub const WM_RBUTTONUP: u32 = 0x0205;
pub const WM_MBUTTONDOWN: u32 = 0x0207;
pub const WM_MBUTTONUP: u32 = 0x0208;
pub const WM_MOUSEWHEEL: u32 = 0x020A;
pub const WM_XBUTTONDOWN: u32 = 0x020B;
pub const WM_XBUTTONUP: u32 = 0x020C;
pub const WM_MOUSEHWHEEL: u32 = 0x020E;
pub const VK_ESCAPE: u32 = 0x1B;

/// What a GetMessageW return value means for a message loop: a message to
/// dispatch (non-zero), WM_QUIT (0), or an error (-1). Treating -1 as a
/// message, as `BOOL::as_bool` does, spins the loop forever.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Pumped {
    Message,
    Quit,
    Failed,
}

pub fn pumped(get_message: i32) -> Pumped {
    match get_message {
        0 => Pumped::Quit,
        -1 => Pumped::Failed,
        _ => Pumped::Message,
    }
}

/// When the hook thread dies, Esc twice can no longer be seen: the session
/// stops as if the user pressed it (fail-safe), and the run ends.
pub fn hooks_lost(t: f64) -> [UserEvent; 2] {
    let esc = |t| UserEvent {
        kind: UserEventKind::KeyDown { escape: true },
        tag: 0,
        t,
    };
    [esc(t), esc(t + 0.01)]
}

/// Input that stops a typed line in drive mode: a key or button press or a
/// scroll by the user, not the agent's own tagged input. Releases and plain
/// pointer moves do not count.
pub fn counts_as_user_input(e: &UserEvent) -> bool {
    e.tag != freefall_client_core::safety::EVENT_TAG
        && matches!(
            e.kind,
            UserEventKind::KeyDown { .. } | UserEventKind::MouseDown | UserEventKind::Scroll
        )
}

/// KBDLLHOOKSTRUCT fields to an event. `extra` is dwExtraInfo.
pub fn keyboard(wparam: u32, vk: u32, extra: usize, t: f64) -> Option<UserEvent> {
    let kind = match wparam {
        WM_KEYDOWN | WM_SYSKEYDOWN => UserEventKind::KeyDown {
            escape: vk == VK_ESCAPE,
        },
        WM_KEYUP | WM_SYSKEYUP => UserEventKind::KeyUp,
        _ => return None,
    };
    Some(UserEvent {
        kind,
        tag: extra as i64,
        t,
    })
}

/// MSLLHOOKSTRUCT fields to an event. `extra` is dwExtraInfo.
pub fn mouse(wparam: u32, extra: usize, t: f64) -> Option<UserEvent> {
    let kind = match wparam {
        WM_MOUSEMOVE => UserEventKind::MouseMove,
        WM_LBUTTONDOWN | WM_RBUTTONDOWN | WM_MBUTTONDOWN | WM_XBUTTONDOWN => UserEventKind::MouseDown,
        WM_LBUTTONUP | WM_RBUTTONUP | WM_MBUTTONUP | WM_XBUTTONUP => UserEventKind::MouseUp,
        WM_MOUSEWHEEL | WM_MOUSEHWHEEL => UserEventKind::Scroll,
        _ => return None,
    };
    Some(UserEvent {
        kind,
        tag: extra as i64,
        t,
    })
}

/// Filters the talk key's own keys out of the user-input monitor: the
/// chord's modifiers held just before the main key (Ctrl+Space by default)
/// and the main key's press and release are not user takeover input.
///
/// A modifier key down waits for the next key: when the talk key's main key
/// follows with its modifiers down, the whole chord is swallowed; any
/// other key or mouse event sends the waiting modifiers on first, so
/// Ctrl+C, a Ctrl+click or Ctrl alone still takes over. Esc (or anything
/// else) pressed while holding the talk key still reaches the session.
pub struct TalkFilter {
    modifiers: Vec<u32>,
    main: u32,
    pending: Vec<UserEvent>,
    down: bool,
}

fn key_event(down: bool, vk: u32, extra: usize, t: f64) -> UserEvent {
    UserEvent {
        kind: if down {
            UserEventKind::KeyDown {
                escape: vk == VK_ESCAPE,
            }
        } else {
            UserEventKind::KeyUp
        },
        tag: extra as i64,
        t,
    }
}

fn modifier_is_down(mod_down: &dyn Fn(u32) -> bool, vk: u32) -> bool {
    match vk {
        0x11 => mod_down(0x11) || mod_down(0xA2),
        0x10 => mod_down(0x10) || mod_down(0xA1),
        0x12 => mod_down(0x12) || mod_down(0xA5),
        0x5B => mod_down(0x5B) || mod_down(0x5C),
        _ => mod_down(vk),
    }
}

impl TalkFilter {
    pub fn new(talk: Shortcut) -> Self {
        TalkFilter {
            modifiers: talk.modifier_vks(),
            main: talk.main_vk(),
            pending: Vec::new(),
            down: false,
        }
    }

    /// A filter that passes every key (no talk key: the plain client).
    pub fn none() -> Self {
        TalkFilter {
            modifiers: Vec::new(),
            main: 0,
            pending: Vec::new(),
            down: false,
        }
    }

    /// One key event from the keyboard hook (`down`: pressed, not
    /// released; `mod_down`: whether a virtual key is down now). Returns
    /// the events to forward to the session.
    pub fn key(&mut self, down: bool, vk: u32, extra: usize, t: f64, mod_down: &dyn Fn(u32) -> bool) -> Vec<UserEvent> {
        if self.modifiers.contains(&vk) {
            if down {
                if self.down {
                    // After the talk key went down this modifier is the user's.
                    return vec![key_event(true, vk, extra, t)];
                }
                self.pending.push(key_event(true, vk, extra, t));
                return Vec::new();
            }
            let mut out = self.flush();
            out.push(key_event(false, vk, extra, t));
            return out;
        }
        if vk == self.main {
            if down {
                if self.down {
                    return Vec::new(); // key repeat while the talk key is held
                }
                if self.modifiers.iter().all(|m| modifier_is_down(mod_down, *m)) {
                    // The talk chord: its modifiers and its main key are swallowed.
                    self.pending.clear();
                    self.down = true;
                    return Vec::new();
                }
                let mut out = self.flush();
                out.push(key_event(true, vk, extra, t));
                return out;
            }
            if self.down {
                self.down = false;
                return Vec::new();
            }
            return vec![key_event(false, vk, extra, t)];
        }
        let mut out = self.flush();
        out.push(key_event(down, vk, extra, t));
        out
    }

    /// Mouse input (or exit) while modifier keys wait: the waiting
    /// modifiers go out first, so Ctrl+click is still the user's.
    pub fn flush(&mut self) -> Vec<UserEvent> {
        std::mem::take(&mut self.pending)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::keys::EXTRA_INFO;
    use freefall_client_core::safety::{Decision, InputArbiter};

    #[test]
    fn user_escape_twice_kills_and_agent_input_is_ignored() {
        let mut a = InputArbiter::new();
        let esc = |t| keyboard(WM_KEYDOWN, VK_ESCAPE, 0, t).unwrap();
        assert_eq!(a.observe(esc(0.0), true), Decision::Interrupt);
        assert_eq!(a.observe(esc(0.4), true), Decision::KillAll);
        // The agent's own Esc (tagged) never counts toward Esc twice.
        let mut a = InputArbiter::new();
        let ours = |t| keyboard(WM_KEYDOWN, VK_ESCAPE, EXTRA_INFO, t).unwrap();
        assert_eq!(a.observe(ours(0.0), true), Decision::Ignore);
        assert_eq!(a.observe(ours(0.1), true), Decision::Ignore);
        assert!(!a.kill.stopped());
    }

    #[test]
    fn a_failed_message_loop_stops_instead_of_spinning() {
        assert_eq!(pumped(1), Pumped::Message);
        assert_eq!(pumped(0), Pumped::Quit);
        assert_eq!(pumped(-1), Pumped::Failed, "-1 is an error, not a message");
        let mut a = InputArbiter::new();
        let d: Vec<Decision> = hooks_lost(5.0).into_iter().map(|e| a.observe(e, false)).collect();
        assert_eq!(d.last(), Some(&Decision::KillAll), "losing the hooks stops the session");
    }

    #[test]
    fn user_clicks_take_over_and_unknown_messages_are_skipped() {
        let mut a = InputArbiter::new();
        assert_eq!(
            a.observe(mouse(WM_LBUTTONDOWN, 0, 1.0).unwrap(), true),
            Decision::Interrupt
        );
        assert_eq!(
            a.observe(mouse(WM_LBUTTONDOWN, EXTRA_INFO, 1.1).unwrap(), true),
            Decision::Ignore
        );
        assert_eq!(
            keyboard(WM_SYSKEYDOWN, 0x12, 0, 0.0).unwrap().kind,
            UserEventKind::KeyDown { escape: false }
        );
        assert_eq!(mouse(WM_MOUSEHWHEEL, 0, 0.0).unwrap().kind, UserEventKind::Scroll);
        assert!(mouse(0x0999, 0, 0.0).is_none());
        assert!(keyboard(0x0999, VK_ESCAPE, 0, 0.0).is_none());
    }

    #[test]
    fn the_talk_chord_is_not_user_input_but_ctrl_c_and_esc_still_are() {
        let held = std::cell::RefCell::new(Vec::<u32>::new());
        let down = |vk: u32| held.borrow().contains(&vk);

        // Ctrl+Space: the whole chord is swallowed, never a takeover.
        let mut f = TalkFilter::new(Shortcut::parse("ctrl+space").unwrap());
        held.borrow_mut().push(0x11);
        assert!(
            f.key(true, 0x11, 0, 0.0, &down).is_empty(),
            "Ctrl waits for the talk key"
        );
        held.borrow_mut().push(0x20);
        assert!(
            f.key(true, 0x20, 0, 0.1, &down).is_empty(),
            "Ctrl+Space is the talk key"
        );
        assert!(f.key(true, 0x20, 0, 0.15, &down).is_empty(), "key repeat while held");
        held.borrow_mut().retain(|k| *k != 0x20);
        assert!(f.key(false, 0x20, 0, 0.3, &down).is_empty());
        held.borrow_mut().retain(|k| *k != 0x11);
        // The release is a plain key up (ignored by the arbiter), never a
        // key down that could take over.
        let release = f.key(false, 0x11, 0, 0.4, &down);
        assert!(release.iter().all(|e| e.kind == UserEventKind::KeyUp), "{release:?}");
        // The whole chord was swallowed: the arbiter hears nothing from it.

        // Ctrl pressed and released without Space is still the user's.
        held.borrow_mut().push(0x11);
        assert!(f.key(true, 0x11, 0, 1.0, &down).is_empty());
        held.borrow_mut().retain(|k| *k != 0x11);
        let out = f.key(false, 0x11, 0, 1.1, &down);
        assert_eq!(out.len(), 2);
        assert_eq!(out[0].kind, UserEventKind::KeyDown { escape: false });
        assert_eq!(out[0].t, 1.0);
        assert_eq!(out[1].kind, UserEventKind::KeyUp);

        // Ctrl+C: the waiting Ctrl goes out first, then the C.
        held.borrow_mut().push(0x11);
        assert!(f.key(true, 0x11, 0, 2.0, &down).is_empty());
        let out = f.key(true, 0x43, 0, 2.05, &down);
        assert_eq!(out.len(), 2);
        assert!(out.iter().all(|e| e.kind == UserEventKind::KeyDown { escape: false }));

        // Plain Space (no Ctrl) is ordinary input.
        held.borrow_mut().clear();
        let out = f.key(true, 0x20, 0, 3.0, &down);
        assert_eq!(out.len(), 1);
        assert_eq!(out[0].kind, UserEventKind::KeyDown { escape: false });

        // Esc while the talk key is held still stops (Esc twice); a modifier
        // pressed after the talk key is the user's own.
        let mut f = TalkFilter::new(Shortcut::parse("ctrl+space").unwrap());
        held.borrow_mut().extend([0x11, 0x20]);
        assert!(f.key(true, 0x11, 0, 4.0, &down).is_empty());
        assert!(f.key(true, 0x20, 0, 4.05, &down).is_empty());
        let out = f.key(true, VK_ESCAPE, 0, 4.1, &down);
        assert_eq!(out.len(), 1);
        assert_eq!(out[0].kind, UserEventKind::KeyDown { escape: true });
        let out = f.key(true, 0x10, 0, 4.2, &down);
        assert_eq!(out.len(), 1);

        // F8 has no modifiers: F8 is swallowed, Ctrl+F8 keeps Ctrl.
        let mut f = TalkFilter::new(Shortcut::parse("f8").unwrap());
        held.borrow_mut().clear();
        let out = f.key(true, 0x11, 0, 5.0, &down);
        assert_eq!(out.len(), 1, "Ctrl is not part of the F8 chord");
        let out = f.key(true, 0x77, 0, 5.1, &down);
        assert!(out.is_empty(), "F8 alone is the talk key");
        let out = f.key(false, 0x77, 0, 5.2, &down);
        assert!(out.is_empty());

        // Ctrl+Shift+Space needs both modifiers; Shift+Space alone is not it.
        let mut f = TalkFilter::new(Shortcut::parse("ctrl+shift+space").unwrap());
        held.borrow_mut().clear();
        held.borrow_mut().extend([0x10, 0x20]);
        assert!(f.key(true, 0x10, 0, 6.0, &down).is_empty());
        let out = f.key(true, 0x20, 0, 6.05, &down);
        assert_eq!(out.len(), 2, "Shift and Space go out without Ctrl");

        // Mouse input while a modifier waits sends it on first.
        let mut f = TalkFilter::new(Shortcut::parse("ctrl+space").unwrap());
        held.borrow_mut().clear();
        held.borrow_mut().push(0x11);
        assert!(f.key(true, 0x11, 0, 7.0, &down).is_empty());
        let flushed = f.flush();
        assert_eq!(flushed.len(), 1);
        assert_eq!(flushed[0].kind, UserEventKind::KeyDown { escape: false });
        assert!(f.flush().is_empty());
    }

    #[test]
    fn only_the_users_presses_and_scrolls_stop_a_typed_line() {
        let user = |e: Option<UserEvent>| counts_as_user_input(&e.unwrap());
        assert!(user(keyboard(WM_KEYDOWN, VK_ESCAPE, 0, 0.0)));
        assert!(user(keyboard(WM_SYSKEYDOWN, 0x12, 0, 0.0)));
        assert!(user(mouse(WM_RBUTTONDOWN, 0, 0.0)));
        assert!(user(mouse(WM_MOUSEWHEEL, 0, 0.0)));
        // The agent's own typing is tagged and never stops itself.
        assert!(!user(keyboard(WM_KEYDOWN, 0x41, EXTRA_INFO, 0.0)));
        assert!(!user(mouse(WM_LBUTTONDOWN, EXTRA_INFO, 0.0)));
        // Releases and a bumped mouse do not count.
        assert!(!user(keyboard(WM_KEYUP, 0x10, 0, 0.0)));
        assert!(!user(mouse(WM_LBUTTONUP, 0, 0.0)));
        assert!(!user(mouse(WM_MOUSEMOVE, 0, 0.0)));
    }
}
