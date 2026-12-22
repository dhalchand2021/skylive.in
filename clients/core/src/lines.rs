//! Typed client view of the command lines the brain sends in
//! `computer.commands`, backed by `freefall-lines` (the Rust brain's parity
//! parser):
//!
//! ```text
//! move X Y            click X Y [left|right|middle] [xN]    double X Y
//! drag X1 Y1 X2 Y2    scroll X Y DX DY                       type "text"
//! press KEY[+KEY]     hold KEY | release KEY                 wait MS
//! press #N            type #N "text"                         focus #N
//! open "App or folder"
//! inspect/say/done/note/task/point ...   (no input: acknowledged as noop)
//! ```
//!
//! All grammar, alias, unquoting, number rounding, and key-normalization rules
//! live in `freefall-lines` so the client and brain cannot drift.
//!
//! TODO(draw): drawing on screen (box, circle, arrow, step, label, card, pen,
//! marker, erase, clear, answer; `x-draw` in protocol/freefall-protocol.v1.json
//! and docs/draw.md) is not implemented on Windows and Linux yet. These clients
//! do not send the `draw` capability, so the brain sends them only `point` and
//! the v1 ink lines; an overlay per display, the checks and `draw.event` come later.

use freefall_lines::{Command, Parsed, parse_line_syntax};
use serde_json::Value;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Button {
    Left,
    Right,
    Middle,
}

#[derive(Debug, Clone, PartialEq)]
pub enum Line {
    Move {
        x: i64,
        y: i64,
    },
    Click {
        x: i64,
        y: i64,
        button: Button,
        count: u32,
    },
    Double {
        x: i64,
        y: i64,
    },
    Drag {
        x1: i64,
        y1: i64,
        x2: i64,
        y2: i64,
    },
    Scroll {
        x: i64,
        y: i64,
        dx: i64,
        dy: i64,
    },
    Type {
        text: String,
    },
    Press {
        keys: Vec<String>,
    },
    Hold {
        key: String,
    },
    Release {
        key: String,
    },
    Wait {
        ms: u64,
    },
    PressElement {
        n: u32,
    },
    TypeElement {
        n: u32,
        text: String,
    },
    FocusElement {
        n: u32,
    },
    /// Open or bring forward an app, or open a folder, by name. Posts no input
    /// events, but it acts.
    Open {
        target: String,
    },
    /// say, done, note, task, inspect, point: nothing is posted.
    NoInput {
        verb: String,
    },
}

pub const MAX_TYPE_CHARS: usize = freefall_lines::commands::MAX_TYPE_CHARS;
pub const MAX_WAIT_MS: u64 = freefall_lines::commands::MAX_WAIT_MS as u64;
pub const MAX_OPEN_CHARS: usize = freefall_lines::commands::MAX_OPEN_CHARS;

impl Line {
    pub fn is_element(&self) -> bool {
        matches!(
            self,
            Line::PressElement { .. } | Line::TypeElement { .. } | Line::FocusElement { .. }
        )
    }
    /// The frame-pixel point a pointer line acts on (first point for drag).
    pub fn point(&self) -> Option<(i64, i64)> {
        match *self {
            Line::Move { x, y } | Line::Click { x, y, .. } | Line::Double { x, y } | Line::Scroll { x, y, .. } => {
                Some((x, y))
            }
            Line::Drag { x1, y1, .. } => Some((x1, y1)),
            _ => None,
        }
    }
    pub fn posts_input(&self) -> bool {
        !matches!(self, Line::NoInput { .. } | Line::Wait { .. })
    }
}

fn arg_i64(cmd: &Command, key: &str) -> Result<i64, String> {
    cmd.args
        .get(key)
        .and_then(Value::as_i64)
        .ok_or_else(|| format!("missing integer {key}"))
}

fn arg_u32(cmd: &Command, key: &str) -> Result<u32, String> {
    u32::try_from(arg_i64(cmd, key)?).map_err(|_| format!("{key} out of range"))
}

fn arg_str<'a>(cmd: &'a Command, key: &str) -> Result<&'a str, String> {
    cmd.args
        .get(key)
        .and_then(Value::as_str)
        .ok_or_else(|| format!("missing string {key}"))
}

fn button(name: &str) -> Result<Button, String> {
    match name {
        "left" => Ok(Button::Left),
        "right" => Ok(Button::Right),
        "middle" => Ok(Button::Middle),
        other => Err(format!("unknown mouse button {other:?}")),
    }
}

/// Parse one command line with the shared `freefall-lines` grammar.
pub fn parse(line: &str) -> Result<Line, String> {
    parse_for_platform(line, false)
}

/// Parse one command line, applying Windows key-name rules (`delete` ->
/// `forwarddelete`) when `windows_keys` is true.
pub fn parse_for_platform(line: &str, windows_keys: bool) -> Result<Line, String> {
    let trimmed = line.trim();
    if trimmed.is_empty() {
        return Err("empty line".into());
    }
    let cmd = match parse_line_syntax(line, windows_keys) {
        Some(Parsed::Command(c)) => c,
        Some(Parsed::Rejected(r)) => return Err(r.reason),
        None => {
            return Err(format!(
                "unknown or malformed command {}",
                trimmed.split_whitespace().next().unwrap_or_default()
            ));
        }
    };
    from_command(cmd)
}

fn from_command(cmd: Command) -> Result<Line, String> {
    Ok(match cmd.verb.as_str() {
        "move" => Line::Move {
            x: arg_i64(&cmd, "x")?,
            y: arg_i64(&cmd, "y")?,
        },
        "click" => Line::Click {
            x: arg_i64(&cmd, "x")?,
            y: arg_i64(&cmd, "y")?,
            button: button(arg_str(&cmd, "button")?)?,
            count: arg_u32(&cmd, "count")?,
        },
        "double" => Line::Double {
            x: arg_i64(&cmd, "x")?,
            y: arg_i64(&cmd, "y")?,
        },
        "drag" => Line::Drag {
            x1: arg_i64(&cmd, "x1")?,
            y1: arg_i64(&cmd, "y1")?,
            x2: arg_i64(&cmd, "x2")?,
            y2: arg_i64(&cmd, "y2")?,
        },
        "scroll" => Line::Scroll {
            x: arg_i64(&cmd, "x")?,
            y: arg_i64(&cmd, "y")?,
            dx: arg_i64(&cmd, "dx")?,
            dy: arg_i64(&cmd, "dy")?,
        },
        "type" => Line::Type {
            text: arg_str(&cmd, "text")?.to_string(),
        },
        "press" => {
            let keys = cmd
                .args
                .get("keys")
                .and_then(Value::as_array)
                .ok_or("missing keys")?
                .iter()
                .map(|k| k.as_str().map(String::from).ok_or("non-string key"))
                .collect::<Result<Vec<_>, _>>()?;
            Line::Press { keys }
        }
        "hold" | "release" => {
            let key = match arg_str(&cmd, "key")? {
                "mouse" => format!("mouse_{}", arg_str(&cmd, "button")?),
                k => k.to_string(),
            };
            if cmd.verb == "hold" {
                Line::Hold { key }
            } else {
                Line::Release { key }
            }
        }
        "wait" => {
            let ms = u64::try_from(arg_i64(&cmd, "ms")?).map_err(|_| "wait out of range")?;
            Line::Wait { ms }
        }
        "el_press" => Line::PressElement {
            n: arg_u32(&cmd, "el")?,
        },
        "el_type" => Line::TypeElement {
            n: arg_u32(&cmd, "el")?,
            text: arg_str(&cmd, "text")?.to_string(),
        },
        "el_focus" => Line::FocusElement {
            n: arg_u32(&cmd, "el")?,
        },
        "open" => Line::Open {
            target: arg_str(&cmd, "text")?.to_string(),
        },
        "inspect" | "say" | "done" | "note" | "task" => Line::NoInput { verb: cmd.verb },
        "point" | "point_at" | "el_point" => Line::NoInput { verb: "point".into() },
        other => return Err(format!("unsupported verb {other}")),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_the_demo_script_and_elements() {
        assert_eq!(parse("move 640 360").unwrap(), Line::Move { x: 640, y: 360 });
        assert_eq!(
            parse("click 640 360 right x2").unwrap(),
            Line::Click {
                x: 640,
                y: 360,
                button: Button::Right,
                count: 2
            }
        );
        assert_eq!(
            parse(r#"type "hello \"you\"\n""#).unwrap(),
            Line::Type {
                text: "hello \"you\"\n".into()
            }
        );
        assert_eq!(
            parse("press cmd+Space").unwrap(),
            Line::Press {
                keys: vec!["cmd".into(), "space".into()]
            }
        );
        assert_eq!(parse("press #3").unwrap(), Line::PressElement { n: 3 });
        assert_eq!(parse("click #3").unwrap(), Line::PressElement { n: 3 });
        assert_eq!(
            parse(r#"type #2 "Jev""#).unwrap(),
            Line::TypeElement {
                n: 2,
                text: "Jev".into()
            }
        );
        assert_eq!(parse("focus #9").unwrap(), Line::FocusElement { n: 9 });
        assert_eq!(
            parse(r#"say "This is a dry run.""#).unwrap(),
            Line::NoInput { verb: "say".into() }
        );
        assert_eq!(
            parse(r#"point 10 20 "Here""#).unwrap(),
            Line::NoInput { verb: "point".into() }
        );
        assert_eq!(
            parse(r#"point #3 "Button""#).unwrap(),
            Line::NoInput { verb: "point".into() }
        );
        assert_eq!(parse("drag 1 2 3 4").unwrap().point(), Some((1, 2)));
        assert_eq!(parse("hold Control").unwrap(), Line::Hold { key: "control".into() });
        assert_eq!(
            parse("hold mouse").unwrap(),
            Line::Hold {
                key: "mouse_left".into()
            }
        );
        assert_eq!(
            parse("hold mouse right").unwrap(),
            Line::Hold {
                key: "mouse_right".into()
            }
        );
        assert_eq!(
            parse("release mouse").unwrap(),
            Line::Release {
                key: "mouse_left".into()
            }
        );
        assert_eq!(parse("release all").unwrap(), Line::Release { key: "all".into() });
        assert!(parse("hold mouse sideways").is_err());
    }

    /// Lines the Python parser accepts and sends on unchanged.
    #[test]
    fn reads_lines_as_models_write_them() {
        let click = |x, y, button| Line::Click { x, y, button, count: 1 };
        assert_eq!(parse("CLICK 10, 20").unwrap(), click(10, 20, Button::Left));
        assert_eq!(parse("click 10.6 20.5").unwrap(), click(11, 20, Button::Left)); // half to even
        assert_eq!(parse("right_click 3 4").unwrap(), click(3, 4, Button::Right));
        assert_eq!(parse("double_click 3 4").unwrap(), Line::Double { x: 3, y: 4 });
        assert_eq!(parse("hover 3 4").unwrap(), Line::Move { x: 3, y: 4 });
        assert_eq!(parse("sleep 250 ms").unwrap(), Line::Wait { ms: 250 });
        for (line, keys) in [
            ("hotkey ctrl + t", ["control", "t"]),
            ("press cmd++", ["cmd", "+"]),
            ("press cmd+,", ["cmd", ","]),
        ] {
            assert_eq!(
                parse(line).unwrap(),
                Line::Press {
                    keys: keys.map(String::from).into()
                },
                "{line}"
            );
        }
        assert_eq!(
            parse_for_platform("press delete", false).unwrap(),
            Line::Press {
                keys: vec!["delete".into()]
            }
        );
        assert_eq!(
            parse_for_platform("press delete", true).unwrap(),
            Line::Press {
                keys: vec!["forwarddelete".into()]
            }
        );
        for (line, text) in [
            ("type hello", "hello"),
            ("write 'hi'", "hi"),
            (r#"type: "a""#, "a"),
            (r#"type "it\'s""#, "it's"),
            (r#"type "C:\dir""#, r"C:\dir"),
            (r#"type "a" b"#, r#""a" b"#),
        ] {
            assert_eq!(parse(line).unwrap(), Line::Type { text: text.into() }, "{line}");
        }
    }

    #[test]
    fn parses_open() {
        let open = parse(r#"open "Notepad""#).unwrap();
        assert_eq!(
            open,
            Line::Open {
                target: "Notepad".into()
            }
        );
        assert!(open.posts_input(), "open acts, so the mode gate applies");
    }

    #[test]
    fn rejects_malformed_and_unsupported_lines() {
        for bad in [
            "",
            "click",
            "click 1",
            "click 1 2 sideways",
            "click 1 2 x9",
            "click 1e3 2",
            "click1 2",
            r#"type "cut off"#,
            r#"type """#,
            "press",
            "press a++b",
            "press +",
            "press boguskey",
            "focus 3",
            "press #0",
            "press #3 x2",
            "right_click #3",
            "type #2 hello",
            "hold mouse sideways",
            "wait 99999",
            "scroll 0 0 0 2147483648",
            r#"open """#,
            "open \"a\nb\"",
            "copy 10 10 100 100",
            "box 10 10 100 100",
            "rm -rf /",
        ] {
            assert!(parse(bad).is_err(), "{bad}");
        }
        let long = format!("type \"{}\"", "a".repeat(MAX_TYPE_CHARS + 1));
        assert!(parse(&long).is_err());
    }
}
