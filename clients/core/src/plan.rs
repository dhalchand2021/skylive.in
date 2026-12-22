//! Frame pixels to global points, and a parsed line to the OS-neutral events
//! an input backend posts. Dry-run reports these as `observed.planned`.

use std::fmt;

use crate::lines::{Button, Line};

/// How the pixels of one frame map to global points.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Mapping {
    /// Area the frame shows, `[x, y, w, h]` in global points.
    pub region: [f64; 4],
    /// `[width, height]` of the frame in pixels.
    pub frame: [u32; 2],
}

impl Mapping {
    pub fn to_global(&self, px: i64, py: i64) -> Result<(f64, f64), String> {
        let [w, h] = self.frame;
        if px < 0 || py < 0 || px >= w as i64 || py >= h as i64 {
            return Err("bad_command: point outside the frame".into());
        }
        let sx = self.region[2] / w as f64;
        let sy = self.region[3] / h as f64;
        Ok((
            self.region[0] + (px as f64 + 0.5) * sx,
            self.region[1] + (py as f64 + 0.5) * sy,
        ))
    }
    /// A frame-pixel rectangle `[x, y, w, h]` in global points: the same
    /// scale as `to_global`, edges kept (no half-pixel centre shift).
    pub fn rect_to_global(&self, rect: [i64; 4]) -> [f64; 4] {
        let sx = self.region[2] / self.frame[0].max(1) as f64;
        let sy = self.region[3] / self.frame[1].max(1) as f64;
        [
            self.region[0] + rect[0] as f64 * sx,
            self.region[1] + rect[1] as f64 * sy,
            rect[2] as f64 * sx,
            rect[3] as f64 * sy,
        ]
    }
    /// Global points (secure-field frames) in frame pixels: the inverse of
    /// `rect_to_global`, for hiding OCR text over a password field.
    pub fn frame_rect(&self, rect: [f64; 4]) -> [f64; 4] {
        let sx = self.frame[0].max(1) as f64 / self.region[2].max(f64::EPSILON);
        let sy = self.frame[1].max(1) as f64 / self.region[3].max(f64::EPSILON);
        [
            (rect[0] - self.region[0]) * sx,
            (rect[1] - self.region[1]) * sy,
            rect[2] * sx,
            rect[3] * sy,
        ]
    }
}

/// How fast the agent's pointer moves in Drive mode (Settings: slow, normal,
/// fast): the macOS "Pointer speed" factors (0.65, 1, 1.6). The user's own
/// mouse is never paced by it.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum PointerSpeed {
    Slow,
    #[default]
    Normal,
    Fast,
}

impl PointerSpeed {
    pub fn as_str(self) -> &'static str {
        match self {
            PointerSpeed::Slow => "slow",
            PointerSpeed::Normal => "normal",
            PointerSpeed::Fast => "fast",
        }
    }
    pub fn parse(s: &str) -> Option<PointerSpeed> {
        match s.trim().to_ascii_lowercase().as_str() {
            "slow" => Some(PointerSpeed::Slow),
            "normal" => Some(PointerSpeed::Normal),
            "fast" => Some(PointerSpeed::Fast),
            _ => None,
        }
    }
    /// One lane step's size, relative to Normal: Slow 0.65x, Fast 1.6x.
    pub fn factor(self) -> f64 {
        match self {
            PointerSpeed::Slow => 0.65,
            PointerSpeed::Normal => 1.0,
            PointerSpeed::Fast => 1.6,
        }
    }
}

#[derive(Debug, Clone, PartialEq)]
pub enum PlannedEvent {
    MouseMove {
        x: f64,
        y: f64,
    },
    MouseDown {
        button: Button,
    },
    MouseUp {
        button: Button,
    },
    /// Wheel lines, positive up and left (CGEvent's sign, as the macOS
    /// client and the Python planner): `plan` turns the protocol's screenshot
    /// pixels (DY > 0 down, DX > 0 right) into these with [`scroll_lines`].
    Scroll {
        dx: i64,
        dy: i64,
    },
    KeyDown {
        key: String,
    },
    KeyUp {
        key: String,
    },
    /// Text typed as Unicode (no clipboard, no layout dependence).
    Unicode {
        text: String,
    },
    Sleep {
        ms: u64,
    },
}

impl fmt::Display for PlannedEvent {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let b = |b: &Button| match b {
            Button::Left => "left",
            Button::Right => "right",
            Button::Middle => "middle",
        };
        match self {
            PlannedEvent::MouseMove { x, y } => write!(f, "mouse_move {x:.1} {y:.1}"),
            PlannedEvent::MouseDown { button } => write!(f, "mouse_down {}", b(button)),
            PlannedEvent::MouseUp { button } => write!(f, "mouse_up {}", b(button)),
            PlannedEvent::Scroll { dx, dy } => write!(f, "scroll {dx} {dy}"),
            PlannedEvent::KeyDown { key } => write!(f, "key_down {key}"),
            PlannedEvent::KeyUp { key } => write!(f, "key_up {key}"),
            PlannedEvent::Unicode { text } => write!(f, "unicode {} chars", text.chars().count()),
            PlannedEvent::Sleep { ms } => write!(f, "sleep {ms}"),
        }
    }
}

/// What the agent holds down after the events it posted (drive mode): keys
/// pressed and not released (`hold control`), and mouse buttons. Input
/// backends keep one, leave these out of the "user holds a modifier" check,
/// and let go of all of them on Esc twice, takeover, a failed post and exit.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Held {
    keys: Vec<String>,
    buttons: Vec<Button>,
    /// Where the last posted move went, and where the first held button went
    /// down (global points): a stop lets go there.
    pointer: Option<(f64, f64)>,
    pressed_at: Option<(f64, f64)>,
}

/// `hold mouse right` parses to the key `mouse_right`: that button.
pub fn mouse_button(key: &str) -> Option<Button> {
    match key {
        "mouse_left" => Some(Button::Left),
        "mouse_right" => Some(Button::Right),
        "mouse_middle" => Some(Button::Middle),
        _ => None,
    }
}

fn button_name(b: Button) -> &'static str {
    match b {
        Button::Left => "mouse_left",
        Button::Right => "mouse_right",
        Button::Middle => "mouse_middle",
    }
}

impl Held {
    /// One event that went out (all of its OS records were accepted).
    pub fn apply(&mut self, e: &PlannedEvent) {
        match e {
            PlannedEvent::KeyDown { key } if !self.keys.contains(key) => self.keys.push(key.clone()),
            PlannedEvent::KeyUp { key } => self.keys.retain(|k| k != key),
            PlannedEvent::MouseMove { x, y } => self.pointer = Some((*x, *y)),
            PlannedEvent::MouseDown { button } if !self.buttons.contains(button) => {
                if self.buttons.is_empty() {
                    self.pressed_at = self.pointer;
                }
                self.buttons.push(*button)
            }
            PlannedEvent::MouseUp { button } => {
                self.buttons.retain(|b| b != button);
                if self.buttons.is_empty() {
                    self.pressed_at = None;
                }
            }
            _ => {}
        }
    }
    pub fn is_empty(&self) -> bool {
        self.keys.is_empty() && self.buttons.is_empty()
    }
    pub fn keys(&self) -> &[String] {
        &self.keys
    }
    /// Names for `computer.input.nack` `released` and `client.state` `held`
    /// (the macOS client's names: keys, then mouse_left and friends).
    pub fn names(&self) -> Vec<String> {
        self.keys
            .iter()
            .cloned()
            .chain(self.buttons.iter().map(|b| button_name(*b).to_string()))
            .collect()
    }
    /// Events that let go of everything: buttons up first, then keys up in
    /// the reverse order they went down.
    pub fn release_events(&self) -> Vec<PlannedEvent> {
        self.buttons
            .iter()
            .map(|b| PlannedEvent::MouseUp { button: *b })
            .chain(self.keys.iter().rev().map(|k| PlannedEvent::KeyUp { key: k.clone() }))
            .collect()
    }
    /// What a stop (Esc twice, takeover, a failed post, exit) lets go with:
    /// a held button first moves back to where it went down, since a button
    /// fires where it is released, then everything goes up as in
    /// `release_events`. A `release all` line uses `release_events`: it ends
    /// a drag where the pointer is.
    pub fn let_go_events(&self) -> Vec<PlannedEvent> {
        let back = match self.pressed_at {
            Some((x, y)) if !self.buttons.is_empty() => Some(PlannedEvent::MouseMove { x, y }),
            _ => None,
        };
        back.into_iter().chain(self.release_events()).collect()
    }
    pub fn clear(&mut self) {
        self.keys.clear();
        self.buttons.clear();
        self.pressed_at = None;
    }
}

/// Screenshot pixels per scroll line: the macOS client's
/// `EventPlan.scrollPxPerLine` and the Python planner's `SCROLL_PX_PER_LINE`.
pub const SCROLL_PX_PER_LINE: i64 = 40;
/// Lines per wheel notch (detent): the brain's `NOTCH_PX` of 120 px is three
/// lines of 40 px, and Windows and the X11 toolkits scroll three lines a notch.
pub const LINES_PER_NOTCH: i64 = 3;

/// Wheel lines for a scroll of `pixels` screenshot pixels, the planners' rule:
/// `-round(pixels / 40)` with Python's half-to-even rounding, and one line the
/// right way for any small non-zero distance. Positive lines move up or left.
pub fn scroll_lines(pixels: i64) -> i64 {
    let lines = (pixels as f64 / SCROLL_PX_PER_LINE as f64).round_ties_even() as i64;
    if lines == 0 { -pixels.signum() } else { -lines }
}

/// Events for a pixel line. Element lines go through accessibility instead.
pub fn plan(line: &Line, map: &Mapping) -> Result<Vec<PlannedEvent>, String> {
    use PlannedEvent::*;
    let at = |x, y| map.to_global(x, y).map(|(x, y)| MouseMove { x, y });
    let click = |button: Button, n: u32| (0..n).flat_map(move |_| [MouseDown { button }, MouseUp { button }]);
    Ok(match line {
        Line::Move { x, y } => vec![at(*x, *y)?],
        Line::Click { x, y, button, count } => std::iter::once(at(*x, *y)?).chain(click(*button, *count)).collect(),
        Line::Double { x, y } => std::iter::once(at(*x, *y)?).chain(click(Button::Left, 2)).collect(),
        Line::Drag { x1, y1, x2, y2 } => vec![
            at(*x1, *y1)?,
            MouseDown { button: Button::Left },
            at(*x2, *y2)?,
            MouseUp { button: Button::Left },
        ],
        Line::Scroll { x, y, dx, dy } => vec![
            at(*x, *y)?,
            Scroll {
                dx: scroll_lines(*dx),
                dy: scroll_lines(*dy),
            },
        ],
        Line::Type { text } => vec![Unicode { text: text.clone() }],
        Line::Press { keys } => keys
            .iter()
            .map(|k| KeyDown { key: k.clone() })
            .chain(keys.iter().rev().map(|k| KeyUp { key: k.clone() }))
            .collect(),
        Line::Hold { key } => vec![match mouse_button(key) {
            Some(button) => MouseDown { button },
            None => KeyDown { key: key.clone() },
        }],
        // `release all` lets go of what the input backend holds (session).
        Line::Release { key } if key == "all" => vec![],
        Line::Release { key } => vec![match mouse_button(key) {
            Some(button) => MouseUp { button },
            None => KeyUp { key: key.clone() },
        }],
        Line::Wait { ms } => vec![Sleep { ms: *ms }],
        Line::PressElement { .. }
        | Line::TypeElement { .. }
        | Line::FocusElement { .. }
        | Line::Open { .. }
        | Line::Copy { .. }
        | Line::Point { .. }
        | Line::PointElement { .. }
        | Line::Draw(_)
        | Line::ClearInk
        | Line::NoInput { .. } => vec![],
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::lines::parse;

    const MAP: Mapping = Mapping {
        region: [100.0, 50.0, 640.0, 400.0],
        frame: [1280, 800],
    };

    #[test]
    fn maps_frame_pixels_into_the_region() {
        assert_eq!(MAP.to_global(0, 0).unwrap(), (100.25, 50.25));
        assert_eq!(MAP.to_global(1279, 799).unwrap(), (739.75, 449.75));
        assert!(MAP.to_global(1280, 0).is_err());
        assert!(MAP.to_global(-1, 0).is_err());
    }

    #[test]
    fn a_stop_lets_go_where_the_button_went_down() {
        let mut h = Held::default();
        for line in ["move 10 72", "hold mouse", "move 70 74"] {
            for e in plan(&parse(line).unwrap(), &MAP).unwrap() {
                h.apply(&e);
            }
        }
        let back = MAP.to_global(10, 72).unwrap();
        assert_eq!(
            h.let_go_events(),
            [
                PlannedEvent::MouseMove { x: back.0, y: back.1 },
                PlannedEvent::MouseUp { button: Button::Left }
            ]
        );
        // A `release all` line ends the drag where the pointer is.
        assert_eq!(h.release_events(), [PlannedEvent::MouseUp { button: Button::Left }]);
        h.apply(&PlannedEvent::MouseUp { button: Button::Left });
        assert!(h.let_go_events().is_empty());
    }

    #[test]
    fn scroll_pixels_become_signed_lines_like_the_other_planners() {
        // Public #322: the protocol's DX/DY are screenshot pixels (DY > 0
        // down), and every client wants wheel lines, positive up and left.
        for (dx, dy, lines_x, lines_y) in [
            (0, 360, 0, -9), // "scroll down": three notches of 120 px
            (120, -5, -3, 1),
            (-1, 0, 1, 0),
            (59, -60, -1, 2),
            (100, -100, -2, 2), // half lines round to even, as in the Python planner
        ] {
            let line = Line::Scroll { x: 0, y: 0, dx, dy };
            assert_eq!(
                plan(&line, &MAP).unwrap(),
                [
                    PlannedEvent::MouseMove { x: 100.25, y: 50.25 },
                    PlannedEvent::Scroll {
                        dx: lines_x,
                        dy: lines_y
                    },
                ]
            );
        }
        // The frame scale does not change the distance: lines, not pixels.
        assert_eq!(scroll_lines(0), 0);
        assert!(scroll_lines(i64::MIN) > 0);
        assert!(scroll_lines(i64::MAX) < 0);
    }

    #[test]
    fn plans_clicks_combos_and_text() {
        let click = plan(&parse("click 640 360").unwrap(), &MAP).unwrap();
        assert_eq!(
            click.iter().map(ToString::to_string).collect::<Vec<_>>(),
            ["mouse_move 420.2 230.2", "mouse_down left", "mouse_up left"]
        );
        let combo = plan(&parse("press cmd+shift+t").unwrap(), &MAP).unwrap();
        assert_eq!(
            combo.iter().map(ToString::to_string).collect::<Vec<_>>(),
            [
                "key_down cmd",
                "key_down shift",
                "key_down t",
                "key_up t",
                "key_up shift",
                "key_up cmd"
            ]
        );
        // The plan never carries typed text into logs, only its length.
        let typed = plan(&parse(r#"type "secret words""#).unwrap(), &MAP).unwrap();
        assert_eq!(typed[0].to_string(), "unicode 12 chars");
        assert!(plan(&parse("click 5000 5").unwrap(), &MAP).is_err());
    }

    #[test]
    fn held_tracks_holds_and_releases_in_reverse() {
        let mut h = Held::default();
        for line in [
            "hold control",
            "hold shift",
            "press a",
            "hold mouse",
            "hold mouse right",
            "release mouse right",
        ] {
            for e in plan(&parse(line).unwrap(), &MAP).unwrap() {
                h.apply(&e);
            }
        }
        assert_eq!(h.names(), ["control", "shift", "mouse_left"]);
        assert!(
            plan(&parse("release all").unwrap(), &MAP).unwrap().is_empty(),
            "the session releases all"
        );
        assert_eq!(
            h.release_events(),
            vec![
                PlannedEvent::MouseUp { button: Button::Left },
                PlannedEvent::KeyUp { key: "shift".into() },
                PlannedEvent::KeyUp { key: "control".into() },
            ]
        );
        h.apply(&PlannedEvent::KeyUp { key: "control".into() });
        assert_eq!(h.keys(), ["shift"]);
        h.clear();
        assert!(h.is_empty() && h.release_events().is_empty());
    }

    #[test]
    fn ocr_rects_map_between_frame_pixels_and_global_points_at_mixed_dpi() {
        // 100%, 125%, 150% and 200% displays with negative and offset origins.
        for (scale, origin) in [
            (1.0, [0.0, 0.0]),
            (1.25, [-1920.0, 0.0]),
            (1.5, [0.0, -300.0]),
            (2.0, [1280.0, 40.0]),
        ] {
            let region = [origin[0], origin[1], 1280.0 / scale, 800.0 / scale];
            let m = Mapping {
                region,
                frame: [1280, 800],
            };
            let rect = [100, 200, 160, 40];
            let g = m.rect_to_global(rect);
            assert!((g[2] - 160.0 / scale).abs() < 1e-9, "{scale}: {g:?}");
            assert!((g[3] - 40.0 / scale).abs() < 1e-9, "{scale}: {g:?}");
            let back = m.frame_rect(g);
            for (a, b) in back.iter().zip(rect.iter()) {
                assert!((a - *b as f64).abs() < 1e-6, "{scale}: {back:?}");
            }
            // The box centre maps to the centre pixel either way: `to_global`
            // adds the half-pixel centre shift, within one pixel's width.
            let (gx, gy) = m.to_global(rect[0] + rect[2] / 2, rect[1] + rect[3] / 2).unwrap();
            let half = (1.0 / scale).max(0.5);
            assert!((gx - (g[0] + g[2] / 2.0)).abs() <= half);
            assert!((gy - (g[1] + g[3] / 2.0)).abs() <= half);
        }
    }
}
