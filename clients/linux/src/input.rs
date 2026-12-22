//! Planned events to Linux input operations, and the background-mode rule.
//!
//! Background mode never touches the pointer or the keyboard: on Linux it
//! acts only through AT-SPI on the bound target's elements (`press #N`,
//! `type #N`, `focus #N`), so coordinate input is refused there. Drive mode
//! posts system input through XTest (X11) or the RemoteDesktop portal
//! (Wayland); both use the operations below.

use freefall_client_core::backend::Input;
use freefall_client_core::lines::Button;
use freefall_client_core::plan::PlannedEvent;
use freefall_client_core::privacy::TargetBinding;
use freefall_client_core::protocol::Mode;

use crate::keysyms;

#[derive(Debug, Clone, PartialEq)]
pub enum Op {
    /// Absolute pointer position in global points (X11 root pixels).
    Motion {
        x: f64,
        y: f64,
    },
    Button {
        button: Button,
        press: bool,
    },
    /// X button 4 to 7, `count` clicks.
    Scroll {
        x_button: u8,
        count: u32,
    },
    Key {
        keysym: u32,
        press: bool,
    },
    Sleep {
        ms: u64,
    },
}

pub fn ops(events: &[PlannedEvent]) -> Result<Vec<Op>, String> {
    let mut out = Vec::new();
    for e in events {
        match e {
            PlannedEvent::MouseMove { x, y } => out.push(Op::Motion { x: *x, y: *y }),
            PlannedEvent::MouseDown { button } => out.push(Op::Button {
                button: *button,
                press: true,
            }),
            PlannedEvent::MouseUp { button } => out.push(Op::Button {
                button: *button,
                press: false,
            }),
            PlannedEvent::Scroll { dx, dy } => {
                for (b, n) in keysyms::scroll_buttons(*dx, *dy) {
                    out.push(Op::Scroll { x_button: b, count: n });
                }
            }
            PlannedEvent::KeyDown { key } => out.push(Op::Key {
                keysym: keysyms::keysym(key)?,
                press: true,
            }),
            PlannedEvent::KeyUp { key } => out.push(Op::Key {
                keysym: keysyms::keysym(key)?,
                press: false,
            }),
            PlannedEvent::Unicode { text } => {
                for c in text.chars() {
                    let keysym = keysyms::char_keysym(c).ok_or("bad_command: control character in text")?;
                    out.push(Op::Key { keysym, press: true });
                    out.push(Op::Key { keysym, press: false });
                }
            }
            PlannedEvent::Sleep { ms } => out.push(Op::Sleep { ms: *ms }),
        }
    }
    Ok(out)
}

/// Keys and the mouse button drive mode currently holds down, so a stop can
/// let go of them. A scroll is a click, not a hold.
#[derive(Debug, Default, Clone, PartialEq, Eq)]
pub struct Hold {
    keys: Vec<u32>,
    button: Option<Button>,
}

impl Hold {
    pub fn is_empty(&self) -> bool {
        self.keys.is_empty() && self.button.is_none()
    }

    pub fn has_key(&self, keysym: u32) -> bool {
        self.keys.contains(&keysym)
    }

    pub fn names(&self) -> Vec<String> {
        let mut names = Vec::new();
        if self.button.is_some() {
            names.push("mouse".into());
        }
        for keysym in &self.keys {
            names.push(format!("keysym {keysym:#x}"));
        }
        names
    }

    pub fn note_key(&mut self, keysym: u32, press: bool) {
        if press {
            if !self.keys.contains(&keysym) {
                self.keys.push(keysym);
            }
        } else {
            self.keys.retain(|k| *k != keysym);
        }
    }

    pub fn note_button(&mut self, button: Button, press: bool) {
        if press {
            self.button = Some(button);
        } else if self.button == Some(button) {
            self.button = None;
        }
    }

    /// Button up first, then key ups from last to first.
    pub fn release_ops(&self) -> Vec<Op> {
        let mut out = Vec::new();
        if let Some(button) = self.button {
            out.push(Op::Button { button, press: false });
        }
        for keysym in self.keys.iter().rev() {
            out.push(Op::Key {
                keysym: *keysym,
                press: false,
            });
        }
        out
    }

    pub fn clear(&mut self) {
        self.keys.clear();
        self.button = None;
    }
}

pub fn contains(rect: [f64; 4], x: f64, y: f64) -> bool {
    let (rx, ry, rw, rh) = (rect[0], rect[1], rect[2], rect[3]);
    rw > 0.0 && rh > 0.0 && x >= rx && y >= ry && x < rx + rw && y < ry + rh
}

/// Private drive: a move, press or scroll must land on the bound target, and
/// a key goes out only while that target is in front. Releasing is always
/// allowed. `cursor` is where the pointer is before this batch.
pub fn guard_private(
    events: &[PlannedEvent],
    cursor: (f64, f64),
    on_target: &dyn Fn(f64, f64) -> bool,
    keys_on_target: bool,
) -> Result<(), String> {
    let mut at = cursor;
    for event in events {
        match event {
            PlannedEvent::MouseMove { x, y } => {
                at = (*x, *y);
                if !on_target(*x, *y) {
                    return Err("off_target_window".into());
                }
            }
            PlannedEvent::MouseDown { .. } | PlannedEvent::Scroll { .. } if !on_target(at.0, at.1) => {
                return Err("off_target_window".into());
            }
            PlannedEvent::KeyDown { .. } | PlannedEvent::Unicode { .. } if !keys_on_target => {
                return Err("off_target_window: the target app is not in front".into());
            }
            _ => {}
        }
    }
    Ok(())
}

pub const BACKGROUND_REFUSAL: &str = "bad_command: background mode on Linux acts on elements only (press #N, type #N, focus #N); pointer and keys need drive mode";

/// Background and dry-run input: posts nothing. Drive mode gets a real backend.
pub struct ElementsOnly;

impl Input for ElementsOnly {
    fn name(&self) -> &'static str {
        "at-spi"
    }
    fn post(
        &mut self,
        _events: &[PlannedEvent],
        mode: Mode,
        _target: Option<TargetBinding>,
    ) -> Result<&'static str, String> {
        match mode {
            Mode::Background => Err(BACKGROUND_REFUSAL.into()),
            Mode::Drive => Err("bad_command: drive mode was not set up for this session".into()),
            Mode::DryRun | Mode::Guide => Err("bad_command: this mode posts nothing".into()),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn scroll_commands_keep_the_page_direction() {
        // Public #322: `scroll X Y DX DY` is in screenshot pixels, DY > 0
        // down. 120 px (the brain's NOTCH_PX) are one click.
        use freefall_client_core::lines::parse;
        use freefall_client_core::plan::{Mapping, plan};

        let map = Mapping {
            region: [0.0, 0.0, 128.0, 96.0],
            frame: [128, 96],
        };
        let scroll = |s: &str| ops(&plan(&parse(s).unwrap(), &map).unwrap()).unwrap();
        assert_eq!(
            scroll("scroll 64 48 0 360")[1..],
            [Op::Scroll { x_button: 5, count: 3 }]
        );
        assert_eq!(
            scroll("scroll 64 48 80 -120")[1..],
            [
                Op::Scroll { x_button: 4, count: 1 },
                Op::Scroll { x_button: 7, count: 1 },
            ]
        );
        assert_eq!(scroll("scroll 64 48 0 3")[1..], [Op::Scroll { x_button: 5, count: 1 }]);
        assert_eq!(
            scroll("scroll 64 48 -80000 0")[1..],
            [Op::Scroll {
                x_button: 6,
                count: 100
            }]
        );
    }

    #[test]
    fn events_to_ops() {
        let ev = vec![
            PlannedEvent::MouseMove { x: 10.5, y: 20.5 },
            PlannedEvent::MouseDown { button: Button::Left },
            PlannedEvent::MouseUp { button: Button::Left },
            PlannedEvent::Scroll { dx: 0, dy: -6 },
            PlannedEvent::KeyDown { key: "ctrl".into() },
            PlannedEvent::KeyUp { key: "ctrl".into() },
            PlannedEvent::Unicode { text: "é\n".into() },
            PlannedEvent::Sleep { ms: 5 },
        ];
        let o = ops(&ev).unwrap();
        assert_eq!(o[0], Op::Motion { x: 10.5, y: 20.5 });
        assert_eq!(o[3], Op::Scroll { x_button: 5, count: 2 });
        assert_eq!(
            o[4],
            Op::Key {
                keysym: 0xffe3,
                press: true
            }
        );
        assert_eq!(
            &o[6..10],
            &[
                Op::Key {
                    keysym: 0xe9,
                    press: true
                },
                Op::Key {
                    keysym: 0xe9,
                    press: false
                },
                Op::Key {
                    keysym: 0xff0d,
                    press: true
                },
                Op::Key {
                    keysym: 0xff0d,
                    press: false
                },
            ]
        );
        assert!(ops(&[PlannedEvent::KeyDown { key: "hyper".into() }]).is_err());
        assert!(ops(&[PlannedEvent::Unicode { text: "\u{7}".into() }]).is_err());
    }

    #[test]
    fn a_hold_releases_the_button_then_the_keys_in_reverse() {
        let mut hold = Hold::default();
        hold.note_key(0xffe3, true);
        hold.note_key(0x61, true);
        hold.note_button(Button::Left, true);
        assert_eq!(
            hold.release_ops(),
            vec![
                Op::Button {
                    button: Button::Left,
                    press: false
                },
                Op::Key {
                    keysym: 0x61,
                    press: false
                },
                Op::Key {
                    keysym: 0xffe3,
                    press: false
                },
            ]
        );
        hold.clear();
        assert!(hold.is_empty());
    }

    #[test]
    fn private_drive_stays_on_the_target() {
        let window = [10.0, 20.0, 100.0, 50.0];
        let on = |x, y| contains(window, x, y);
        let inside = PlannedEvent::MouseMove { x: 15.0, y: 25.0 };
        let click = PlannedEvent::MouseDown { button: Button::Left };
        assert!(guard_private(&[inside.clone(), click.clone()], (0.0, 0.0), &on, true).is_ok());
        assert_eq!(
            guard_private(&[PlannedEvent::MouseMove { x: 0.0, y: 0.0 }], (15.0, 25.0), &on, true),
            Err("off_target_window".into())
        );
        assert_eq!(
            guard_private(&[click], (0.0, 0.0), &on, true),
            Err("off_target_window".into())
        );
        assert_eq!(
            guard_private(&[PlannedEvent::Unicode { text: "a".into() }], (15.0, 25.0), &on, false),
            Err("off_target_window: the target app is not in front".into())
        );
        assert!(guard_private(&[PlannedEvent::KeyUp { key: "a".into() }], (0.0, 0.0), &on, false).is_ok());
    }

    #[test]
    fn background_never_posts_coordinates() {
        let mut i = ElementsOnly;
        let r = i.post(&[PlannedEvent::MouseMove { x: 1.0, y: 1.0 }], Mode::Background, None);
        assert_eq!(r, Err(BACKGROUND_REFUSAL.into()));
        assert!(i.post(&[], Mode::Guide, None).is_err());
    }
}
