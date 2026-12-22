//! The command lines the brain sends in `computer.commands`, the same grammar
//! as the Python and Swift parsers:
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
//! The brain strips bullets, backticks and `click(...)` brackets, then sends
//! most lines as the model wrote them: `hotkey ctrl+t`, `click 10, 20` and
//! `type hello` arrive like that and must mean here what the brain checked.
//! Element lines always arrive in the form above.
//!
//! Draw lines (`x-draw` in protocol/freefall-protocol.v1.json) never act:
//! they place shapes, ink and the written answer card on the overlay,
//! acknowledged with `observed.via` overlay, in every mode (Guide included).
//! `point X Y ["label"]` shows a guide pointer; `clear` clears every drawing.
//! The grammar and placements are in [`crate::draw`].

use crate::draw::{self, DrawSpec};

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
    /// Copy that part of the screenshot to the clipboard as a picture. The
    /// picture comes with the command; no input events, but it acts.
    Copy {
        x: i64,
        y: i64,
        w: i64,
        h: i64,
    },
    /// `point X Y ["label"]`: a guide pointer on the overlay, never input.
    Point {
        x: i64,
        y: i64,
        label: Option<String>,
    },
    /// `point #N ["label"]`: a guide pointer at an element's centre.
    PointElement {
        n: u32,
        label: Option<String>,
    },
    /// A draw line from `x-draw` (box, circle, arrow, pen, answer...).
    Draw(DrawSpec),
    /// `clear`: clear every drawing on the overlay.
    ClearInk,
    /// say, done, note, task, inspect, point "..." (pointer lane): nothing
    /// is posted.
    NoInput {
        verb: String,
    },
}

pub const MAX_TYPE_CHARS: usize = 2_000;
pub const MAX_WAIT_MS: u64 = 10_000;
pub const MAX_OPEN_CHARS: usize = 200;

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
        !matches!(
            self,
            Line::NoInput { .. }
                | Line::Wait { .. }
                | Line::Draw(_)
                | Line::ClearInk
                | Line::Point { .. }
                | Line::PointElement { .. }
        )
    }
}

/// Arguments, separated by spaces or commas.
fn tokens(rest: &str) -> impl Iterator<Item = &str> {
    rest.split(|c: char| c.is_whitespace() || c == ',')
        .filter(|t| !t.is_empty())
}

/// A whole or decimal number in the i32 range, rounded half to even like the
/// Python and Swift parsers. No exponents.
pub(crate) fn int(tok: Option<&str>) -> Result<i64, String> {
    let t = tok.ok_or("missing number")?;
    let unsigned = t.strip_prefix('-').unwrap_or(t);
    let (whole, part) = unsigned.split_once('.').unwrap_or((unsigned, "0"));
    if [whole, part]
        .iter()
        .any(|s| s.is_empty() || !s.bytes().all(|b| b.is_ascii_digit()))
    {
        return Err("not a number".into());
    }
    let v = t.parse::<f64>().map_err(|_| "not a number")?;
    if !(i32::MIN as f64..=i32::MAX as f64).contains(&v) {
        return Err("number out of range".into());
    }
    Ok(v.round_ties_even() as i64)
}

/// `#N` and what follows it.
fn element_id(rest: &str) -> Result<(u32, &str), String> {
    let digits = rest.strip_prefix('#').ok_or("missing #N")?;
    let end = digits.find(|c: char| !c.is_ascii_digit()).unwrap_or(digits.len());
    let (n, tail) = digits.split_at(end);
    match n.parse::<u32>() {
        Ok(n) if (1..=100_000).contains(&n) && !tail.starts_with(is_word) => Ok((n, tail.trim())),
        _ => Err("bad element id".into()),
    }
}

fn is_word(c: char) -> bool {
    c.is_alphanumeric() || c == '_'
}

fn is_quoted(s: &str) -> bool {
    s.len() >= 2 && s.starts_with(['"', '\'']) && s.chars().next() == s.chars().last()
}

/// The text of a line: quoted (`"` or `'`, with `\\ \" \' \n \t` escapes) or as
/// written. An unknown escape stays as it is, so the client types exactly the
/// text the brain checked.
pub(crate) fn unquote(s: &str) -> Result<String, String> {
    let s = s.trim();
    let Some(quote) = s.chars().next().filter(|c| matches!(c, '"' | '\'')) else {
        return Ok(s.into());
    };
    let mut escaped = false;
    let closed = s[1..].chars().any(|c| {
        let end = !escaped && c == quote;
        escaped = !escaped && c == '\\';
        end
    });
    if !closed {
        return Err("unterminated string".into());
    }
    if !is_quoted(s) {
        return Ok(s.into());
    }
    let mut out = String::new();
    let mut chars = s[1..s.len() - 1].chars();
    while let Some(c) = chars.next() {
        if c != '\\' {
            out.push(c);
            continue;
        }
        match chars.next() {
            Some('n') => out.push('\n'),
            Some('t') => out.push('\t'),
            Some(c @ ('"' | '\'' | '\\')) => out.push(c),
            Some(c) => out.extend(['\\', c]),
            None => out.push('\\'),
        }
    }
    Ok(out)
}

fn typed(text: String) -> Result<String, String> {
    match text.chars().count() {
        0 => Err("type needs text".into()),
        n if n > MAX_TYPE_CHARS => Err("text too long".into()),
        _ => Ok(text),
    }
}

/// `cmd+shift+t`, `ctrl + t`, `cmd++` (cmd and "+").
fn combo(rest: &str) -> Result<Vec<String>, String> {
    if !rest.contains('+') {
        return Ok(vec![tokens(rest).next().ok_or("missing key")?.to_ascii_lowercase()]);
    }
    let text = rest.split_whitespace().collect::<String>().to_ascii_lowercase();
    let mut keys: Vec<String> = text.split('+').map(String::from).collect();
    if text.ends_with("++") {
        keys.truncate(keys.len() - 2);
        keys.push("+".into());
    }
    if keys.iter().any(String::is_empty) {
        return Err("empty key in combo".into());
    }
    Ok(keys)
}

/// Other names the brain accepts for a verb and sends on unchanged.
fn canonical(verb: &str) -> &str {
    match verb {
        "doubleclick" | "double_click" | "dblclick" => "double",
        "rightclick" | "right_click" => "click",
        "mouse_move" | "hover" => "move",
        "key" | "hotkey" | "keypress" => "press",
        "sleep" => "wait",
        "finish" => "done",
        "write" => "type",
        "rect" | "rectangle" => "box",
        "oval" => "ellipse",
        "polyline" => "stroke",
        "highlighter" => "marker",
        "badge" => "step",
        "eraser" => "erase",
        "callout" => "card",
        v => v,
    }
}

/// The next word of a line (separated by spaces or commas) and what follows.
fn next_word(rest: &str) -> (Option<&str>, &str) {
    let rest = rest.trim_start_matches(|c: char| c.is_whitespace() || c == ',');
    if rest.is_empty() {
        return (None, "");
    }
    let end = rest.find(|c: char| c.is_whitespace() || c == ',').unwrap_or(rest.len());
    (Some(&rest[..end]), &rest[end..])
}

/// The optional quoted label after a point: None when absent, Err when the
/// tail is not one short quoted string.
fn point_label(raw: &str, what: &str) -> Result<Option<String>, String> {
    let mut tail = raw.trim();
    if let Some(t) = tail.strip_prefix(':') {
        tail = t.trim();
    }
    if tail.is_empty() {
        return Ok(None);
    }
    if !is_quoted(tail) {
        return Err(format!("{what} takes an optional quoted label: {what} \"label\""));
    }
    let text = unquote(tail)?;
    let text = text.split_whitespace().collect::<Vec<_>>().join(" ");
    if text.chars().count() > draw::MAX_LABEL || text.chars().any(char::is_control) {
        return Err(format!("{what} takes an optional quoted label: {what} \"label\""));
    }
    Ok((!text.is_empty()).then_some(text))
}

/// `point X Y ["label"]`, `point #N ["label"]`, or the brain's pointer lane
/// `point "..."`, which posts nothing.
fn parse_point(rest: &str) -> Result<Line, String> {
    if rest.starts_with('#') {
        let (n, tail) = element_id(rest)?;
        let label = point_label(tail, "point #N")?;
        return Ok(Line::PointElement { n, label });
    }
    let (tx, r1) = next_word(rest);
    let (ty, r2) = next_word(r1);
    let (Some(tx), Some(ty)) = (tx, ty) else {
        return Ok(Line::NoInput { verb: "point".into() });
    };
    let (Ok(x), Ok(y)) = (int(Some(tx)), int(Some(ty))) else {
        return Ok(Line::NoInput { verb: "point".into() });
    };
    let label = point_label(r2, "point X Y")?;
    Ok(Line::Point { x, y, label })
}

pub fn parse(line: &str) -> Result<Line, String> {
    let line = line.trim();
    let end = line
        .find(|c: char| !(c.is_ascii_alphabetic() || c == '_'))
        .unwrap_or(line.len());
    let (word, rest) = line.split_at(end);
    if rest.starts_with(is_word) {
        return Err(format!(
            "unknown verb {}",
            line.split_whitespace().next().unwrap_or_default()
        ));
    }
    let word = word.to_ascii_lowercase();
    let right = matches!(word.as_str(), "rightclick" | "right_click");
    let mut verb = canonical(&word).to_string();
    let mut rest = rest.trim();
    if verb == "ink" {
        let end = rest
            .find(|c: char| !(c.is_ascii_alphabetic() || c == '_'))
            .unwrap_or(rest.len());
        let (sub, tail) = rest.split_at(end);
        let subverb = canonical(&sub.to_ascii_lowercase()).to_string();
        if sub.is_empty() || tail.starts_with(is_word) || !(draw::is_draw_verb(&subverb) || subverb == "clear") {
            return Err("ink needs a shape: box, circle, arrow, line, pen, clear...".into());
        }
        verb = subverb;
        rest = tail.trim();
    }
    if verb == "focus" || (matches!(verb.as_str(), "press" | "click" | "type") && rest.starts_with('#')) {
        return element(&verb, right, rest);
    }
    if verb == "point" {
        return parse_point(rest);
    }
    if verb == "clear" {
        if rest.is_empty() {
            return Ok(Line::ClearInk);
        }
        return Err("clear takes nothing".into());
    }
    if draw::DrawShape::parse(&verb).is_some() {
        return draw::parse(&verb, rest).map(Line::Draw);
    }
    let quoted = rest.strip_prefix(':').unwrap_or(rest); // `type: "text"` is accepted too
    let mut toks = tokens(rest);
    Ok(match verb.as_str() {
        "move" => Line::Move {
            x: int(toks.next())?,
            y: int(toks.next())?,
        },
        "click" => {
            let (x, y) = (int(toks.next())?, int(toks.next())?);
            let mut button = if right { Button::Right } else { Button::Left };
            let mut count = 1;
            for t in toks {
                match t.to_ascii_lowercase().as_str() {
                    "left" => button = Button::Left,
                    "right" => button = Button::Right,
                    "middle" => button = Button::Middle,
                    "x1" => count = 1,
                    "x2" => count = 2,
                    "x3" => count = 3,
                    _ => return Err(format!("unknown click option {t}")),
                }
            }
            Line::Click { x, y, button, count }
        }
        "double" => Line::Double {
            x: int(toks.next())?,
            y: int(toks.next())?,
        },
        "drag" => Line::Drag {
            x1: int(toks.next())?,
            y1: int(toks.next())?,
            x2: int(toks.next())?,
            y2: int(toks.next())?,
        },
        "scroll" => Line::Scroll {
            x: int(toks.next())?,
            y: int(toks.next())?,
            dx: int(toks.next())?,
            dy: int(toks.next())?,
        },
        "type" => Line::Type {
            text: typed(unquote(quoted)?)?,
        },
        "press" => Line::Press { keys: combo(rest)? },
        "hold" | "release" => {
            let mut key = toks.next().ok_or("missing key")?.to_ascii_lowercase();
            if key == "mouse" {
                // hold mouse [left|right|middle] / release mouse [...]: a button, left by default.
                let button = toks
                    .next()
                    .map(str::to_ascii_lowercase)
                    .unwrap_or_else(|| "left".into());
                if !matches!(button.as_str(), "left" | "right" | "middle") {
                    return Err(format!("unknown mouse button {button:?}"));
                }
                key = format!("mouse_{button}");
            }
            if verb.as_str() == "hold" {
                Line::Hold { key }
            } else {
                Line::Release { key }
            }
        }
        "wait" => match int(toks.next())? {
            ms if (0..=MAX_WAIT_MS as i64).contains(&ms) => Line::Wait { ms: ms as u64 },
            _ => return Err("wait out of range".into()),
        },
        "open" => {
            let target = unquote(quoted)?;
            if target.trim().is_empty()
                || target.chars().count() > MAX_OPEN_CHARS
                || target.chars().any(char::is_control)
            {
                return Err("open needs an app or folder name".into());
            }
            Line::Open { target }
        }
        "copy" => {
            let (x, y, w, h) = (
                int(toks.next())?,
                int(toks.next())?,
                int(toks.next())?,
                int(toks.next())?,
            );
            if w < 8 || h < 8 {
                return Err("copy needs W and H of at least 8".into());
            }
            if let Some(extra) = toks.next() {
                return Err(format!("unknown copy option {extra}"));
            }
            Line::Copy { x, y, w, h }
        }
        "inspect" | "say" | "done" | "note" | "task" => Line::NoInput { verb: verb.clone() },
        "" => return Err("empty line".into()),
        other => return Err(format!("unknown verb {other}")),
    })
}

/// `press #N`, `click #N`, `type #N "text"`, `focus #N`.
fn element(verb: &str, right: bool, rest: &str) -> Result<Line, String> {
    let (n, tail) = element_id(rest)?;
    if verb == "type" {
        if !is_quoted(tail) {
            return Err("type #N needs quoted text".into());
        }
        return Ok(Line::TypeElement {
            n,
            text: typed(unquote(tail)?)?,
        });
    }
    if right || !tail.is_empty() {
        return Err(format!("{verb} #N takes no options"));
    }
    Ok(if verb == "focus" {
        Line::FocusElement { n }
    } else {
        Line::PressElement { n }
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
            ("hotkey ctrl + t", ["ctrl", "t"]),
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
    fn parses_copy() {
        let copy = parse("copy 10 20 300 200").unwrap();
        assert_eq!(
            copy,
            Line::Copy {
                x: 10,
                y: 20,
                w: 300,
                h: 200
            }
        );
        assert_eq!(copy.point(), None, "copy has no single pointer point");
        assert!(copy.posts_input(), "copy acts, so the mode gate applies");
        assert!(!copy.is_element());
        for bad in [
            "copy 10 20 4 200",
            "copy 10 20 300 4",
            "copy 10 20 300",
            "copy 1 2 8 8 x",
        ] {
            assert!(parse(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn parses_draw_point_and_clear_lines_that_never_post_input() {
        let boxed = parse("box 10 20 300 200 \"Save\" keep").unwrap();
        match &boxed {
            Line::Draw(spec) => {
                assert_eq!(spec.shape, draw::DrawShape::Box);
                assert_eq!(spec.nums, vec![10, 20, 300, 200]);
                assert_eq!(spec.text.as_deref(), Some("Save"));
                assert!(spec.keep);
            }
            other => panic!("{other:?}"),
        }
        assert!(!boxed.posts_input(), "drawings never act");
        assert_eq!(parse("clear").unwrap(), Line::ClearInk);
        assert!(!parse("clear").unwrap().posts_input());
        assert!(parse("clear now").is_err());
        // Aliases and the `ink` prefix.
        assert!(matches!(parse("rect 1 2 30 40").unwrap(), Line::Draw(d) if d.shape == draw::DrawShape::Box));
        assert!(matches!(parse("ink arrow 1 2 30 40").unwrap(), Line::Draw(d) if d.shape == draw::DrawShape::Arrow));
        assert!(matches!(parse("ink clear").unwrap(), Line::ClearInk));
        assert!(parse("ink sideways 1 2").is_err());
        // `point X Y ["label"]`, `point #N ["label"]` show a guide pointer;
        // the pointer lane `point "..."` stays a noop.
        assert_eq!(
            parse("point 100 200").unwrap(),
            Line::Point {
                x: 100,
                y: 200,
                label: None
            }
        );
        assert_eq!(
            parse("point 100 200 \"Save here\"").unwrap(),
            Line::Point {
                x: 100,
                y: 200,
                label: Some("Save here".into())
            }
        );
        assert!(!parse("point 100 200").unwrap().posts_input());
        assert_eq!(
            parse("point #3 \"Save\"").unwrap(),
            Line::PointElement {
                n: 3,
                label: Some("Save".into())
            }
        );
        assert_eq!(
            parse(r#"point "Show the button""#).unwrap(),
            Line::NoInput { verb: "point".into() }
        );
        assert!(parse("point 100 200 label").is_err());
        // Draw lines never post input and have no single pointer point.
        assert_eq!(boxed.point(), None);
        assert!(!boxed.is_element());
        assert!(parse("box 1 2 3").is_err());
        assert!(parse("circle 1 2").is_err());
        assert!(parse("arrow 1 2 3").is_err());
        assert!(parse("step 0 1 2").is_err());
        assert!(parse("erase").is_err());
        assert!(parse("label 1 2 \"Enter your password\"").is_err());
    }

    #[test]
    fn rejects_malformed_lines() {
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
            "rm -rf /",
        ] {
            assert!(parse(bad).is_err(), "{bad}");
        }
        let long = format!("type \"{}\"", "a".repeat(MAX_TYPE_CHARS + 1));
        assert!(parse(&long).is_err());
    }
}
