//! Drawing on the user's screen: the `x-draw` lines of the protocol (box,
//! highlight, circle, ellipse, line, arrow, stroke, step, label, card, text,
//! pen, marker, erase and answer), their pure geometry, the board of drawings
//! on screen with its limits, the checks (drawing turned off, password
//! fields), the answer card's text and layout, and hit-testing on the
//! overlay. Mirrors `app/Sources/FreefallCore/Draw.swift` and
//! `DrawGeometry.swift`; the Windows overlay draws what this module places.

use serde::Serialize;

use crate::lines;
use crate::plan::Mapping;
use crate::protocol::DisplayInfo;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum DrawShape {
    Box,
    Highlight,
    Circle,
    Ellipse,
    Line,
    Arrow,
    Stroke,
    Step,
    Label,
    Card,
    Text,
    Pen,
    Marker,
    Erase,
    Answer,
}

impl DrawShape {
    pub fn as_str(self) -> &'static str {
        match self {
            DrawShape::Box => "box",
            DrawShape::Highlight => "highlight",
            DrawShape::Circle => "circle",
            DrawShape::Ellipse => "ellipse",
            DrawShape::Line => "line",
            DrawShape::Arrow => "arrow",
            DrawShape::Stroke => "stroke",
            DrawShape::Step => "step",
            DrawShape::Label => "label",
            DrawShape::Card => "card",
            DrawShape::Text => "text",
            DrawShape::Pen => "pen",
            DrawShape::Marker => "marker",
            DrawShape::Erase => "erase",
            DrawShape::Answer => "answer",
        }
    }

    /// A draw verb or one of its aliases (`rect`, `oval`, `polyline`,
    /// `highlighter`, `badge`, `eraser`, `callout`).
    pub fn parse(verb: &str) -> Option<DrawShape> {
        Some(match verb {
            "box" | "rect" | "rectangle" => DrawShape::Box,
            "highlight" => DrawShape::Highlight,
            "circle" => DrawShape::Circle,
            "ellipse" | "oval" => DrawShape::Ellipse,
            "line" => DrawShape::Line,
            "arrow" => DrawShape::Arrow,
            "stroke" | "polyline" => DrawShape::Stroke,
            "step" | "badge" => DrawShape::Step,
            "label" => DrawShape::Label,
            "card" | "callout" => DrawShape::Card,
            "text" => DrawShape::Text,
            "pen" => DrawShape::Pen,
            "marker" | "highlighter" => DrawShape::Marker,
            "erase" | "eraser" => DrawShape::Erase,
            "answer" => DrawShape::Answer,
            _ => return None,
        })
    }

    /// Shapes that also take `#N` (an element of the turn's table).
    pub fn takes_element(self) -> bool {
        matches!(
            self,
            DrawShape::Box
                | DrawShape::Highlight
                | DrawShape::Circle
                | DrawShape::Ellipse
                | DrawShape::Arrow
                | DrawShape::Step
                | DrawShape::Label
                | DrawShape::Card
                | DrawShape::Answer
        )
    }

    fn takes_label(self) -> bool {
        matches!(
            self,
            DrawShape::Box
                | DrawShape::Highlight
                | DrawShape::Circle
                | DrawShape::Ellipse
                | DrawShape::Arrow
                | DrawShape::Step
        )
    }

    fn needs_text(self) -> bool {
        matches!(
            self,
            DrawShape::Label | DrawShape::Card | DrawShape::Text | DrawShape::Answer
        )
    }

    fn takes_width(self) -> bool {
        matches!(
            self,
            DrawShape::Line
                | DrawShape::Arrow
                | DrawShape::Stroke
                | DrawShape::Pen
                | DrawShape::Marker
                | DrawShape::Box
                | DrawShape::Highlight
                | DrawShape::Circle
                | DrawShape::Ellipse
        )
    }

    fn takes_icon(self) -> bool {
        matches!(
            self,
            DrawShape::Label | DrawShape::Card | DrawShape::Step | DrawShape::Answer
        )
    }

    fn paced(self) -> bool {
        matches!(self, DrawShape::Stroke | DrawShape::Pen | DrawShape::Marker)
    }

    /// Ink drawn at a pace (pen and marker).
    pub fn is_ink(self) -> bool {
        matches!(self, DrawShape::Pen | DrawShape::Marker)
    }

    /// The card shapes (a note and the written answer) take the whole card
    /// for a click; shapes take only their outline, label or badge.
    pub fn is_card(self) -> bool {
        matches!(self, DrawShape::Card | DrawShape::Answer)
    }
}

/// Draw verbs plus `clear`.
pub fn is_draw_verb(verb: &str) -> bool {
    verb == "clear" || DrawShape::parse(verb).is_some()
}

pub const MAX_LABEL: usize = 120;
pub const MAX_TEXT: usize = 120;
pub const MAX_CARD: usize = 600;
pub const MAX_ANSWER: usize = 4000;
pub const MAX_STROKE_POINTS: usize = 48;
pub const MAX_INK_MOVES: usize = 64;
pub const MAX_STEP: i64 = 99;
pub const MAX_WIDTH: i64 = 24;
pub const MIN_SPEED: i64 = 50;
pub const MAX_SPEED: i64 = 4000;
pub const SLOW_SPEED: i64 = 300;
pub const NORMAL_SPEED: i64 = 700;
pub const FAST_SPEED: i64 = 1600;
/// Drawings on screen at once (the oldest one not kept goes first) and kept ones.
pub const MAX_ON_SCREEN: usize = 24;
pub const MAX_KEPT: usize = 8;
/// Seconds a drawing stays before it fades (unless kept).
pub const LIFE: f64 = 6.0;
pub const FADE_IN: f64 = 0.15;
pub const FADE_OUT: f64 = 0.8;
/// A guide pointer's ring stays this long.
pub const GUIDE_LIFE: f64 = 4.0;
pub const COLORS: [&str; 15] = [
    "red", "orange", "yellow", "green", "mint", "teal", "cyan", "blue", "indigo", "purple", "pink", "brown", "gray",
    "white", "black",
];
/// Icons a drawing may not wear (they would pass a mark off as the system's).
pub const REFUSED_ICONS: [&str; 2] = ["apple.logo", "applelogo"];
/// Lowest alpha in `#RRGGBBAA`.
pub const MIN_ALPHA: u8 = 0x40;

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct DrawSpec {
    pub shape: DrawShape,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub nums: Vec<i64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub element: Option<u32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub step: Option<i64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub text: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub id: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub color: Option<String>,
    #[serde(skip_serializing_if = "is_false")]
    pub keep: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub icon: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub width: Option<i64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub speed: Option<i64>,
    #[serde(skip_serializing_if = "is_false")]
    pub straight: bool,
}

fn is_false(b: &bool) -> bool {
    !*b
}

impl DrawSpec {
    pub fn new(shape: DrawShape) -> DrawSpec {
        DrawSpec {
            shape,
            nums: Vec::new(),
            element: None,
            step: None,
            text: None,
            id: None,
            color: None,
            keep: false,
            icon: None,
            width: None,
            speed: None,
            straight: false,
        }
    }
}

/// Split on spaces, tabs, newlines and commas outside quotes (the raw tokens,
/// quotes kept). None when a quoted string is not closed.
fn tokens(rest: &str) -> Option<Vec<String>> {
    let s: Vec<char> = rest.chars().collect();
    let mut out = Vec::new();
    let mut i = 0;
    while i < s.len() {
        while i < s.len() && matches!(s[i], ' ' | '\t' | ',' | '\n' | '\r') {
            i += 1;
        }
        if i >= s.len() {
            return Some(out);
        }
        if s[i] == '"' || s[i] == '\'' {
            let q = s[i];
            let start = i;
            let mut j = i + 1;
            let mut closed = false;
            while j < s.len() {
                if s[j] == '\\' {
                    j += 2;
                    continue;
                }
                if s[j] == q {
                    closed = true;
                    break;
                }
                j += 1;
            }
            if !closed || j >= s.len() {
                return None;
            }
            out.push(s[start..=j].iter().collect());
            i = j + 1;
        } else {
            let start = i;
            while i < s.len() && !matches!(s[i], ' ' | '\t' | '\n' | '\r' | ',' | '"' | '\'') {
                i += 1;
            }
            out.push(s[start..i].iter().collect());
        }
    }
    Some(out)
}

fn quoted(t: &str) -> bool {
    let mut chars = t.chars();
    let Some(first) = chars.next() else {
        return false;
    };
    t.chars().count() >= 2 && (first == '"' || first == '\'') && chars.last() == Some(first)
}

fn number(t: &str) -> Option<i64> {
    lines::int(Some(t)).ok()
}

fn element_ref(t: &str) -> Option<u32> {
    let digits = t.strip_prefix('#')?;
    if digits.is_empty() || digits.len() > 6 || !digits.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    digits.parse().ok()
}

fn printable(s: &str, allow_newlines: bool) -> bool {
    !s.chars()
        .any(|c| c.is_control() && !(allow_newlines && matches!(c, '\n' | '\t')))
}

fn secret_refusal(shape: DrawShape) -> String {
    format!(
        "{} text asks for a password or code: Freefall never asks for one on screen",
        shape.as_str()
    )
}

/// A simple word check for the verbs that ask the user for a credential
/// (the mirror of `draw._ASKS_SECRET`). No regex crate: the patterns are
/// ASCII keywords between word boundaries.
const SECRET_VERBS: [&str; 17] = [
    "enter", "type", "give", "send", "share", "tell", "provide", "paste", "input", "write", "re-enter", "reenter",
    "confirm", "submit", "say", "read out", "what",
];
const SECRET_NOUNS: [&str; 12] = [
    "password",
    "passcode",
    "passphrase",
    "pin",
    "verification code",
    "security code",
    "one-time code",
    "one time code",
    "2fa code",
    "login code",
    "sms code",
    "authentication code",
];

fn is_word(c: char) -> bool {
    c.is_alphanumeric() || c == '_'
}

fn at_boundary(chars: &[char], i: usize) -> bool {
    match chars.get(i) {
        Some(c) => !is_word(*c),
        None => true,
    }
}

fn before_boundary(chars: &[char], i: usize) -> bool {
    i == 0 || !is_word(chars[i - 1])
}

fn starts_at(chars: &[char], i: usize, word: &str) -> bool {
    let w: Vec<char> = word.chars().collect();
    if i + w.len() > chars.len() || chars[i..i + w.len()] != w[..] {
        return false;
    }
    at_boundary(chars, i + w.len())
}

/// Text that asks the user for a credential.
pub fn asks_for_secret(s: &str) -> bool {
    let chars: Vec<char> = s.chars().flat_map(|c| c.to_lowercase()).collect();
    for i in 0..chars.len() {
        if !before_boundary(&chars, i) {
            continue;
        }
        let mut verb_end = None;
        for v in SECRET_VERBS {
            let w: Vec<char> = v.chars().collect();
            if i + w.len() <= chars.len() && chars[i..i + w.len()] == w[..] && at_boundary(&chars, i + w.len()) {
                if v == "what" {
                    // what's / what is
                    if starts_at(&chars, i + 4, "'s") {
                        verb_end = Some(i + 6);
                        break;
                    }
                    if starts_at(&chars, i + 5, "is") {
                        verb_end = Some(i + 7);
                        break;
                    }
                } else {
                    verb_end = Some(i + w.len());
                    break;
                }
            }
        }
        let Some(start) = verb_end else {
            continue;
        };
        let max = (start + 30).min(chars.len());
        for k in start..=max {
            if k > start && matches!(chars[k - 1], '.' | '\n') {
                break;
            }
            if !before_boundary(&chars, k) {
                continue;
            }
            for n in SECRET_NOUNS {
                let w: Vec<char> = n.chars().collect();
                if k + w.len() <= chars.len() && chars[k..k + w.len()] == w[..] {
                    let mut end = k + w.len();
                    if chars.get(end) == Some(&'s') {
                        end += 1;
                    }
                    if at_boundary(&chars, end) {
                        return true;
                    }
                }
            }
        }
    }
    false
}

/// `[text](url)` becomes `text` and `<scheme:...>` its plain address:
/// nothing on the overlay is a live link.
pub fn strip_links(s: &str) -> String {
    let chars: Vec<char> = s.chars().collect();
    let mut out = String::new();
    let mut i = 0;
    while i < chars.len() {
        let c = chars[i];
        if c == '[' {
            // text up to ']' (no newline), then '(' url up to ')' (no newline)
            let mut j = i + 1;
            while j < chars.len() && chars[j] != ']' && chars[j] != '\n' {
                j += 1;
            }
            if j < chars.len() && chars[j] == ']' && chars.get(j + 1) == Some(&'(') {
                let mut k = j + 2;
                while k < chars.len() && chars[k] != ')' && chars[k] != '\n' {
                    k += 1;
                }
                if k < chars.len() && chars[k] == ')' {
                    out.extend(&chars[i + 1..j]);
                    i = k + 1;
                    continue;
                }
            }
        }
        if c == '<' {
            let mut j = i + 1;
            if chars.get(j).is_some_and(|c| c.is_ascii_alphabetic()) {
                j += 1;
                while chars
                    .get(j)
                    .is_some_and(|c| c.is_ascii_alphanumeric() || matches!(c, '+' | '.' | '-'))
                {
                    j += 1;
                }
                if chars.get(j) == Some(&':') {
                    j += 1;
                    let mut ok = true;
                    while j < chars.len() && chars[j] != '>' {
                        if chars[j].is_whitespace() {
                            ok = false;
                            break;
                        }
                        j += 1;
                    }
                    if ok && j < chars.len() && chars[j] == '>' {
                        out.extend(&chars[i + 1..j]);
                        i = j + 1;
                        continue;
                    }
                }
            }
        }
        out.push(c);
        i += 1;
    }
    out
}

fn text_of(raw: &str, shape: DrawShape) -> Result<String, String> {
    let t = lines::unquote(raw)?;
    let verb = shape.as_str();
    if matches!(shape, DrawShape::Card | DrawShape::Answer) {
        let limit = if shape == DrawShape::Card { MAX_CARD } else { MAX_ANSWER };
        let s = t.trim();
        if s.is_empty() {
            return Err(format!("{verb} needs text"));
        }
        if s.chars().count() > limit {
            return Err(format!("{verb} text longer than {limit} chars"));
        }
        if !printable(s, true) {
            return Err(format!("{verb} text has control characters"));
        }
        let plain = strip_links(s);
        if asks_for_secret(&plain) {
            return Err(secret_refusal(shape));
        }
        return Ok(plain);
    }
    let s = t.split_whitespace().collect::<Vec<_>>().join(" ");
    let limit = MAX_LABEL;
    if shape.needs_text() && s.is_empty() {
        return Err(format!("{verb} needs text"));
    }
    if s.chars().count() > limit || !printable(&s, false) {
        return Err(format!("{verb} text must be 1-{limit} printable chars on one line"));
    }
    if asks_for_secret(&s) {
        return Err(secret_refusal(shape));
    }
    Ok(s)
}

fn needs(shape: DrawShape) -> &'static str {
    match shape {
        DrawShape::Box => "box needs X Y W H or #N",
        DrawShape::Highlight => "highlight needs X Y W H",
        DrawShape::Ellipse => "ellipse needs X Y W H or #N",
        DrawShape::Circle => "circle needs X Y R",
        DrawShape::Line => "line needs X1 Y1 X2 Y2",
        DrawShape::Arrow => "arrow needs X1 Y1 X2 Y2",
        DrawShape::Label => "label needs X Y \"text\" or #N \"text\"",
        DrawShape::Card => "card needs X Y \"text\" or #N \"text\"",
        DrawShape::Text => "text needs X Y \"text\"",
        DrawShape::Stroke => "stroke needs 2-48 points: X1 Y1 X2 Y2 ...",
        DrawShape::Pen => "pen needs X Y then moves DX DY",
        DrawShape::Marker => "marker needs X Y then moves DX DY",
        DrawShape::Step => "step needs K X Y or K #N",
        DrawShape::Erase => "erase needs @id or X Y W H",
        DrawShape::Answer => "answer needs \"text\" (answer \"...\", answer #N \"...\", answer X Y \"...\")",
    }
}

fn counts(shape: DrawShape) -> Option<usize> {
    match shape {
        DrawShape::Box | DrawShape::Highlight | DrawShape::Ellipse | DrawShape::Line | DrawShape::Arrow => Some(4),
        DrawShape::Circle => Some(3),
        DrawShape::Label | DrawShape::Card | DrawShape::Text => Some(2),
        _ => None,
    }
}

fn valid_id(name: &str) -> bool {
    (1..=24).contains(&name.len())
        && name
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
}

fn is_hex(s: &str) -> bool {
    !s.is_empty() && s.bytes().all(|b| b.is_ascii_hexdigit())
}

fn valid_icon(value: &str) -> bool {
    (1..=48).contains(&value.len())
        && value
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'.')
}

fn options(spec: &mut DrawSpec, opts: &[String]) -> Result<(), String> {
    let verb = spec.shape.as_str();
    for o in opts {
        let (key, eq, value) = match o.split_once('=') {
            Some((k, v)) => (k.to_ascii_lowercase(), true, v.to_string()),
            None => (o.to_ascii_lowercase(), false, String::new()),
        };
        if let Some(name) = o
            .strip_prefix('@')
            .or_else(|| eq.then_some(value.as_str()).filter(|_| key == "id"))
        {
            if !valid_id(name) {
                return Err(format!("bad id '{o}': 1-24 letters, digits, - or _"));
            }
            spec.id = Some(name.to_string());
        } else if key == "keep" && !eq {
            spec.keep = true;
        } else if key == "straight" && !eq && spec.shape == DrawShape::Arrow {
            spec.straight = true;
        } else if ((key == "color" || key == "colour") && eq) || (!eq && COLORS.contains(&key.as_str())) {
            let c = if eq { value } else { key };
            let lower = c.to_ascii_lowercase();
            if COLORS.contains(&lower.as_str()) {
                spec.color = Some(lower);
            } else if let Some(hex) = lower.strip_prefix('#')
                && (hex.len() == 6 || hex.len() == 8)
                && is_hex(hex)
            {
                if hex.len() == 8 {
                    let a = u8::from_str_radix(&hex[6..], 16).map_err(|_| format!("unknown color '{c}'"))?;
                    if a < MIN_ALPHA {
                        return Err(format!(
                            "color '{c}' is nearly invisible: alpha at least {MIN_ALPHA:02x}"
                        ));
                    }
                }
                spec.color = Some(lower);
            } else {
                return Err(format!(
                    "unknown color '{c}': use a name (red, orange, yellow, green, mint, teal...) or #RRGGBB"
                ));
            }
        } else if key == "icon" && eq && spec.shape.takes_icon() {
            if !valid_icon(&value) {
                return Err(format!("bad icon '{value}': an SF Symbol name like star.fill"));
            }
            if REFUSED_ICONS.contains(&value.as_str()) {
                return Err(format!(
                    "icon '{value}' is not allowed: a drawing never wears the system's marks"
                ));
            }
            spec.icon = Some(value);
        } else if key == "width" && eq && spec.shape.takes_width() {
            match number(&value) {
                Some(w) if (1..=MAX_WIDTH).contains(&w) => spec.width = Some(w),
                _ => return Err(format!("width must be 1-{MAX_WIDTH}")),
            }
        } else if key == "speed" && eq && spec.shape.paced() {
            let preset = match value.to_ascii_lowercase().as_str() {
                "slow" => Some(SLOW_SPEED),
                "normal" => Some(NORMAL_SPEED),
                "fast" => Some(FAST_SPEED),
                _ => None,
            };
            match preset.or_else(|| number(&value)) {
                Some(s) if (MIN_SPEED..=MAX_SPEED).contains(&s) => spec.speed = Some(s),
                _ => {
                    return Err(format!("speed must be slow, normal, fast or {MIN_SPEED}-{MAX_SPEED}"));
                }
            }
        } else {
            return Err(format!("unknown {verb} option '{o}'"));
        }
    }
    Ok(())
}

fn geometry(spec: &mut DrawSpec, nums: &[i64]) -> Result<(), String> {
    let shape = spec.shape;
    let verb = shape.as_str();
    let n = nums.len();
    if let Some(c) = counts(shape) {
        if n != c {
            return Err(needs(shape).into());
        }
    } else {
        match shape {
            DrawShape::Step => {
                if n != 2 {
                    return Err(needs(DrawShape::Step).into());
                }
            }
            DrawShape::Stroke => {
                if n % 2 != 0 || !(4..=2 * MAX_STROKE_POINTS).contains(&n) {
                    return Err(needs(DrawShape::Stroke).into());
                }
            }
            DrawShape::Pen | DrawShape::Marker => {
                if n % 2 != 0 || !(4..=2 + 2 * MAX_INK_MOVES).contains(&n) {
                    return Err(format!("{verb} needs X Y then 1-{MAX_INK_MOVES} moves DX DY"));
                }
            }
            DrawShape::Erase => {
                let none = n == 0 && spec.id.is_some() && spec.color.is_none() && !spec.keep && spec.icon.is_none();
                if !none && (n != 4 || spec.id.is_some() || spec.color.is_some() || spec.keep) {
                    return Err(needs(DrawShape::Erase).into());
                }
            }
            DrawShape::Answer if n != 0 && n != 2 => {
                return Err(needs(DrawShape::Answer).into());
            }
            _ => {}
        }
    }
    match shape {
        DrawShape::Box | DrawShape::Highlight | DrawShape::Ellipse | DrawShape::Erase if n == 4 => {
            if nums[2] <= 0 || nums[3] <= 0 {
                return Err(format!("{verb} needs positive W H"));
            }
        }
        DrawShape::Circle => {
            if nums[2] <= 0 {
                return Err("circle needs a positive R".into());
            }
        }
        DrawShape::Line | DrawShape::Arrow if nums[0] == nums[2] && nums[1] == nums[3] => {
            return Err(format!("{verb} needs two different points"));
        }
        _ => {}
    }
    spec.nums = nums.to_vec();
    Ok(())
}

/// Whether the line's points are inside the frame (`width` x `height` frame
/// pixels). Separate from [`parse`] so the session checks them against the
/// frame mapping the command names.
pub fn check_bounds(spec: &DrawSpec, width: i64, height: i64) -> Result<(), String> {
    if spec.element.is_some() {
        return Ok(());
    }
    let shape = spec.shape;
    let verb = shape.as_str();
    let n = &spec.nums;
    let in_bounds = |x: i64, y: i64| x >= 0 && y >= 0 && x < width && y < height;
    let count = n.len();
    match shape {
        DrawShape::Box | DrawShape::Highlight | DrawShape::Ellipse | DrawShape::Erase if count == 4 => {
            let (x, y, bw, bh) = (n[0], n[1], n[2], n[3]);
            if !in_bounds(x, y) {
                return Err(format!("{verb} corner {x},{y} outside screenshot"));
            }
            if x + bw > width || y + bh > height {
                return Err(format!("{verb} {x},{y} {bw}x{bh} runs outside screenshot"));
            }
        }
        DrawShape::Circle => {
            if !in_bounds(n[0], n[1]) {
                return Err(format!("circle centre {},{} outside screenshot", n[0], n[1]));
            }
            if n[2] > width.max(height) {
                return Err("circle R larger than the screenshot".into());
            }
        }
        DrawShape::Line | DrawShape::Arrow => {
            if !(in_bounds(n[0], n[1]) && in_bounds(n[2], n[3])) {
                return Err(format!("{verb} point outside screenshot"));
            }
        }
        DrawShape::Stroke => {
            for j in (0..count).step_by(2) {
                if !in_bounds(n[j], n[j + 1]) {
                    return Err("stroke point outside screenshot".into());
                }
            }
        }
        DrawShape::Pen | DrawShape::Marker => {
            let (mut cx, mut cy) = (n[0], n[1]);
            if !in_bounds(cx, cy) {
                return Err(format!("{verb} start {cx},{cy} outside screenshot"));
            }
            for j in (2..count).step_by(2) {
                cx += n[j];
                cy += n[j + 1];
                if !in_bounds(cx, cy) {
                    return Err(format!("{verb} runs outside screenshot at {cx},{cy}"));
                }
            }
        }
        _ => {
            if count == 2 && !in_bounds(n[0], n[1]) {
                return Err(format!("{verb} {},{} outside screenshot", n[0], n[1]));
            }
        }
    }
    Ok(())
}

/// One draw line (`verb` lowercased, aliases resolved by
/// [`DrawShape::parse`]; `rest` after the verb).
pub fn parse(verb: &str, rest: &str) -> Result<DrawSpec, String> {
    let shape = DrawShape::parse(verb).ok_or_else(|| format!("unknown verb {verb}"))?;
    let mut toks = tokens(rest).ok_or("unterminated quoted string")?;
    if shape == DrawShape::Answer
        && let Some(first) = toks.first()
        && let Some(stripped) = first.strip_prefix(':')
    {
        if stripped.is_empty() {
            toks.remove(0);
        } else {
            toks[0] = stripped.to_string();
        }
    }
    let first = toks.first().cloned().unwrap_or_default();
    let first_num = number(&first).is_some();
    let mut starts = !first.is_empty()
        && (first_num
            || element_ref(&first).is_some()
            || quoted(&first)
            || (shape == DrawShape::Erase && first.starts_with('@')));
    if shape == DrawShape::Answer && !toks.is_empty() && !starts {
        // `answer The menu is at the top`: the rest is the text.
        let mut body = rest.trim().trim_start_matches(':').trim().to_string();
        if body.is_empty() {
            return Err(needs(DrawShape::Answer).into());
        }
        body = format!("\"{}\"", body.replace('"', "\\\""));
        toks = vec![body];
        starts = true;
    }
    if !starts {
        return Err(needs(shape).into());
    }
    let mut spec = DrawSpec::new(shape);
    let mut i = 0;
    let mut nums: Vec<i64> = Vec::new();
    if shape == DrawShape::Step {
        let k = first_num
            .then(|| number(&first))
            .flatten()
            .ok_or(needs(DrawShape::Step))?;
        if !(1..=MAX_STEP).contains(&k) {
            return Err(format!("step number must be 1-{MAX_STEP}"));
        }
        spec.step = Some(k);
        i = 1;
    }
    if i < toks.len()
        && let Some(n) = element_ref(&toks[i])
    {
        if !shape.takes_element() {
            return Err(format!("{verb} takes coordinates, not #N"));
        }
        if !(1..=100_000).contains(&n) {
            return Err(format!("no element #{n} in the table"));
        }
        spec.element = Some(n);
        i += 1;
    } else {
        while i < toks.len()
            && let Some(v) = number(&toks[i])
        {
            nums.push(v);
            i += 1;
        }
    }
    if i < toks.len() && quoted(&toks[i]) {
        let t = text_of(&toks[i], shape)?;
        if !(shape.takes_label() || shape.needs_text()) {
            return Err(format!("{verb} takes no text"));
        }
        spec.text = Some(t);
        i += 1;
    }
    options(&mut spec, &toks[i..])?;
    if shape.needs_text() && spec.text.is_none() {
        return Err(needs(shape).into());
    }
    if spec.element.is_none() {
        geometry(&mut spec, &nums)?;
    }
    if spec.text.as_deref() == Some("") {
        spec.text = None;
    }
    Ok(spec)
}

// ------------------------------------------------------------------ geometry

#[derive(Debug, Clone, Copy, PartialEq, Serialize)]
pub struct Rect {
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
}

impl Rect {
    pub fn new(x: f64, y: f64, w: f64, h: f64) -> Rect {
        Rect { x, y, w, h }
    }
    pub fn min_x(&self) -> f64 {
        self.x
    }
    pub fn min_y(&self) -> f64 {
        self.y
    }
    pub fn max_x(&self) -> f64 {
        self.x + self.w
    }
    pub fn max_y(&self) -> f64 {
        self.y + self.h
    }
    pub fn mid_x(&self) -> f64 {
        self.x + self.w / 2.0
    }
    pub fn mid_y(&self) -> f64 {
        self.y + self.h / 2.0
    }
    pub fn mid(&self) -> [f64; 2] {
        [self.mid_x(), self.mid_y()]
    }
    /// Inset by `dx`, `dy` (positive shrinks, as `CGRect.insetBy`).
    pub fn inset(&self, dx: f64, dy: f64) -> Rect {
        Rect::new(self.x + dx, self.y + dy, self.w - 2.0 * dx, self.h - 2.0 * dy)
    }
    /// Grow by `dx`, `dy` (the same as `insetBy(dx: -dx, dy: -dy)`).
    pub fn expand(&self, dx: f64, dy: f64) -> Rect {
        Rect::new(self.x - dx, self.y - dy, self.w + 2.0 * dx, self.h + 2.0 * dy)
    }
    /// Rectangle edges included, as CoreGraphics' `contains`.
    pub fn contains(&self, p: [f64; 2]) -> bool {
        p[0] >= self.min_x() && p[0] <= self.max_x() && p[1] >= self.min_y() && p[1] <= self.max_y()
    }
    /// Strict overlap: empty or touching rectangles do not intersect.
    pub fn intersects(&self, o: &Rect) -> bool {
        self.w > 0.0
            && self.h > 0.0
            && o.w > 0.0
            && o.h > 0.0
            && self.min_x() < o.max_x()
            && o.min_x() < self.max_x()
            && self.min_y() < o.max_y()
            && o.min_y() < self.max_y()
    }
    pub fn union(&self, o: &Rect) -> Rect {
        let x = self.min_x().min(o.min_x());
        let y = self.min_y().min(o.min_y());
        let x2 = self.max_x().max(o.max_x());
        let y2 = self.max_y().max(o.max_y());
        Rect::new(x, y, x2 - x, y2 - y)
    }
    pub fn intersection(&self, o: &Rect) -> Option<Rect> {
        let x = self.min_x().max(o.min_x());
        let y = self.min_y().max(o.min_y());
        let x2 = self.max_x().min(o.max_x());
        let y2 = self.max_y().min(o.max_y());
        (x2 > x && y2 > y).then(|| Rect::new(x, y, x2 - x, y2 - y))
    }
}

fn bounding(points: &[[f64; 2]]) -> Rect {
    let Some(first) = points.first() else {
        return Rect::new(0.0, 0.0, 0.0, 0.0);
    };
    let (mut min_x, mut min_y, mut max_x, mut max_y) = (first[0], first[1], first[0], first[1]);
    for p in &points[1..] {
        min_x = min_x.min(p[0]);
        min_y = min_y.min(p[1]);
        max_x = max_x.max(p[0]);
        max_y = max_y.max(p[1]);
    }
    Rect::new(min_x, min_y, max_x - min_x, max_y - min_y)
}

/// Where a drawing lands, in global points.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct DrawPlacement {
    pub rect: Rect,
    pub points: Vec<[f64; 2]>,
    pub anchor: [f64; 2],
}

impl DrawPlacement {
    pub fn new(rect: Rect, points: Vec<[f64; 2]>, anchor: Option<[f64; 2]>) -> DrawPlacement {
        DrawPlacement {
            rect,
            points,
            anchor: anchor.unwrap_or([rect.mid_x(), rect.max_y()]),
        }
    }
    pub fn offset(&self, dx: f64, dy: f64) -> DrawPlacement {
        DrawPlacement {
            rect: Rect::new(self.rect.x + dx, self.rect.y + dy, self.rect.w, self.rect.h),
            points: self.points.iter().map(|p| [p[0] + dx, p[1] + dy]).collect(),
            anchor: [self.anchor[0] + dx, self.anchor[1] + dy],
        }
    }
}

/// Map a physical pixel of the frame to global points (the pixel's centre).
fn to_global(m: &Mapping, x: i64, y: i64) -> [f64; 2] {
    let w = m.frame[0] as f64;
    let h = m.frame[1] as f64;
    let sx = m.region[2] / w;
    let sy = m.region[3] / h;
    [m.region[0] + (x as f64 + 0.5) * sx, m.region[1] + (y as f64 + 0.5) * sy]
}

fn scale_delta(m: &Mapping, dx: i64, dy: i64) -> [f64; 2] {
    let sx = m.region[2] / m.frame[0] as f64;
    let sy = m.region[3] / m.frame[1] as f64;
    [dx as f64 * sx, dy as f64 * sy]
}

/// Where `spec` lands. `mapping`: the frame the line was written for.
/// `element`: the element's frame now (global points) for `#N` lines.
/// `bounds`: the display the drawing is on (arrows to an element start in it).
pub fn place(
    spec: &DrawSpec,
    mapping: Option<&Mapping>,
    element: Option<Rect>,
    bounds: Option<Rect>,
) -> Option<DrawPlacement> {
    if let Some(el) = element {
        return place_on_element(spec, &el, bounds);
    }
    let n = &spec.nums;
    if spec.shape == DrawShape::Answer && n.is_empty() {
        return None; // the client picks the place (at the pointer)
    }
    let m = mapping?;
    if m.frame[0] == 0 || m.frame[1] == 0 {
        return None;
    }
    let g = |x: i64, y: i64| to_global(m, x, y);
    match spec.shape {
        DrawShape::Box | DrawShape::Highlight | DrawShape::Ellipse | DrawShape::Erase => {
            if n.len() != 4 {
                return None;
            }
            let a = g(n[0], n[1]);
            let s = scale_delta(m, n[2], n[3]);
            // toGlobal maps a pixel to its centre; the box starts at its corner.
            let half = scale_delta(m, 1, 1);
            let r = Rect::new(a[0] - half[0] / 2.0, a[1] - half[1] / 2.0, s[0], s[1]);
            Some(DrawPlacement::new(r, Vec::new(), None))
        }
        DrawShape::Circle => {
            if n.len() != 3 {
                return None;
            }
            let c = g(n[0], n[1]);
            let r = n[2] as f64 * m.region[2] / m.frame[0] as f64;
            Some(DrawPlacement::new(
                Rect::new(c[0] - r, c[1] - r, 2.0 * r, 2.0 * r),
                Vec::new(),
                None,
            ))
        }
        DrawShape::Line | DrawShape::Arrow => {
            if n.len() != 4 {
                return None;
            }
            let a = g(n[0], n[1]);
            let b = g(n[2], n[3]);
            Some(DrawPlacement::new(bounding(&[a, b]), vec![a, b], Some(a)))
        }
        DrawShape::Stroke => {
            if n.len() < 2 || n.len() % 2 != 0 {
                return None;
            }
            let pts: Vec<[f64; 2]> = n.chunks(2).map(|p| g(p[0], p[1])).collect();
            Some(DrawPlacement::new(bounding(&pts), pts, None))
        }
        DrawShape::Pen | DrawShape::Marker => {
            if n.len() < 4 || n.len() % 2 != 0 {
                return None;
            }
            let mut x = n[0];
            let mut y = n[1];
            let mut pts = vec![g(x, y)];
            for j in (2..n.len()).step_by(2) {
                x += n[j];
                y += n[j + 1];
                pts.push(g(x, y));
            }
            Some(DrawPlacement::new(bounding(&pts), pts, None))
        }
        DrawShape::Step | DrawShape::Label | DrawShape::Card | DrawShape::Text | DrawShape::Answer => {
            if n.len() != 2 {
                return None;
            }
            let p = g(n[0], n[1]);
            Some(DrawPlacement::new(
                Rect::new(p[0] - 13.0, p[1] - 13.0, 26.0, 26.0),
                Vec::new(),
                Some(p),
            ))
        }
    }
}

fn place_on_element(spec: &DrawSpec, el: &Rect, bounds: Option<Rect>) -> Option<DrawPlacement> {
    let c = [el.mid_x(), el.mid_y()];
    match spec.shape {
        DrawShape::Box | DrawShape::Highlight => Some(DrawPlacement::new(el.expand(4.0, 4.0), Vec::new(), None)),
        DrawShape::Ellipse => Some(DrawPlacement::new(el.expand(10.0, 8.0), Vec::new(), None)),
        DrawShape::Circle => {
            let r = (el.w * el.w + el.h * el.h).sqrt() / 2.0 + 4.0;
            Some(DrawPlacement::new(
                Rect::new(c[0] - r, c[1] - r, 2.0 * r, 2.0 * r),
                Vec::new(),
                None,
            ))
        }
        DrawShape::Arrow => {
            let (a, b) = arrow_to_element(el, bounds, 90.0);
            Some(DrawPlacement::new(bounding(&[a, b]), vec![a, b], Some(a)))
        }
        DrawShape::Step => {
            // Pinned to the element's left edge, like a margin number.
            let p = [el.min_x() - 4.0, c[1]];
            Some(DrawPlacement::new(
                Rect::new(p[0] - 13.0, p[1] - 13.0, 26.0, 26.0),
                Vec::new(),
                Some(p),
            ))
        }
        DrawShape::Label => Some(DrawPlacement::new(*el, Vec::new(), Some([c[0], el.max_y() + 6.0]))),
        DrawShape::Card | DrawShape::Answer => Some(DrawPlacement::new(
            *el,
            Vec::new(),
            Some([el.max_x() + 12.0, el.min_y()]),
        )),
        _ => None,
    }
}

/// An arrow that comes in from outside the element (up-left first, then the
/// other corners) and stops just short of its edge.
pub fn arrow_to_element(el: &Rect, bounds: Option<Rect>, reach: f64) -> ([f64; 2], [f64; 2]) {
    let c = [el.mid_x(), el.mid_y()];
    let dirs: [(f64, f64); 4] = [(-1.0, -1.0), (1.0, -1.0), (-1.0, 1.0), (1.0, 1.0)];
    let mut start = [el.min_x() - reach, el.min_y() - reach * 0.6];
    for (dx, dy) in dirs {
        let s = [
            (if dx < 0.0 { el.min_x() } else { el.max_x() }) + dx * reach,
            (if dy < 0.0 { el.min_y() } else { el.max_y() }) + dy * reach * 0.6,
        ];
        let inside = bounds.map(|b| b.inset(12.0, 12.0).contains(s)).unwrap_or(true);
        if inside {
            start = s;
            break;
        }
    }
    let end = edge_point(&el.expand(6.0, 6.0), start, c);
    (start, end)
}

/// Where the segment from `p` to the centre `c` enters `r`.
pub fn edge_point(r: &Rect, p: [f64; 2], c: [f64; 2]) -> [f64; 2] {
    let dx = p[0] - c[0];
    let dy = p[1] - c[1];
    if dx == 0.0 && dy == 0.0 {
        return c;
    }
    let tx = if dx == 0.0 {
        f64::INFINITY
    } else {
        (r.w / 2.0) / dx.abs()
    };
    let ty = if dy == 0.0 {
        f64::INFINITY
    } else {
        (r.h / 2.0) / dy.abs()
    };
    let t = tx.min(ty).min(1.0);
    [c[0] + dx * t, c[1] + dy * t]
}

/// Control point of a curved arrow (quadratic), bending to the side that
/// points up the screen; None when straight.
pub fn arrow_control(a: [f64; 2], b: [f64; 2], straight: bool) -> Option<[f64; 2]> {
    if straight {
        return None;
    }
    let dx = b[0] - a[0];
    let dy = b[1] - a[1];
    let d = (dx * dx + dy * dy).sqrt();
    if d <= 1.0 {
        return None;
    }
    let mut nx = -dy / d;
    let mut ny = dx / d;
    if ny > 0.0 || (ny == 0.0 && nx > 0.0) {
        nx = -nx;
        ny = -ny;
    }
    let bend = (d * 0.2).min(80.0);
    Some([(a[0] + b[0]) / 2.0 + nx * bend, (a[1] + b[1]) / 2.0 + ny * bend])
}

/// Direction (radians) the arrow head points: along the curve at its end.
pub fn head_angle(a: [f64; 2], b: [f64; 2], control: Option<[f64; 2]>) -> f64 {
    let from = control.unwrap_or(a);
    (b[1] - from[1]).atan2(b[0] - from[0])
}

/// The two back corners of an arrow head at `tip`.
pub fn head_corners(tip: [f64; 2], angle: f64, size: f64) -> ([f64; 2], [f64; 2]) {
    let spread = std::f64::consts::PI / 7.0;
    (
        [
            tip[0] - (angle - spread).cos() * size,
            tip[1] - (angle - spread).sin() * size,
        ],
        [
            tip[0] - (angle + spread).cos() * size,
            tip[1] - (angle + spread).sin() * size,
        ],
    )
}

/// Catmull-Rom smoothing: a cubic Bezier per segment through every point.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Segment {
    pub c1: [f64; 2],
    pub c2: [f64; 2],
    pub end: [f64; 2],
}

pub fn smooth_segments(pts: &[[f64; 2]]) -> Vec<Segment> {
    if pts.len() < 2 {
        return Vec::new();
    }
    let mut out = Vec::with_capacity(pts.len() - 1);
    for i in 0..pts.len() - 1 {
        let p0 = pts[i.saturating_sub(1)];
        let p1 = pts[i];
        let p2 = pts[i + 1];
        let p3 = pts[(i + 2).min(pts.len() - 1)];
        let c1 = [p1[0] + (p2[0] - p0[0]) / 6.0, p1[1] + (p2[1] - p0[1]) / 6.0];
        let c2 = [p2[0] - (p3[0] - p1[0]) / 6.0, p2[1] - (p3[1] - p1[1]) / 6.0];
        out.push(Segment { c1, c2, end: p2 });
    }
    out
}

pub fn polyline_length(pts: &[[f64; 2]]) -> f64 {
    pts.windows(2)
        .map(|p| ((p[1][0] - p[0][0]).powi(2) + (p[1][1] - p[0][1]).powi(2)).sqrt())
        .sum()
}

/// The point `fraction` (0...1) of the way along.
pub fn polyline_point(pts: &[[f64; 2]], fraction: f64) -> Option<[f64; 2]> {
    let first = *pts.first()?;
    let total = polyline_length(pts);
    if total <= 0.0 {
        return Some(first);
    }
    let mut left = fraction.clamp(0.0, 1.0) * total;
    for p in pts.windows(2) {
        let (a, b) = (p[0], p[1]);
        let d = ((b[0] - a[0]).powi(2) + (b[1] - a[1]).powi(2)).sqrt();
        if left <= d {
            let k = if d == 0.0 { 0.0 } else { left / d };
            return Some([a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k]);
        }
        left -= d;
    }
    pts.last().copied()
}

/// How long ink takes to draw at `speed` points per second (0.2-6 s).
pub fn polyline_duration(pts: &[[f64; 2]], speed: f64) -> f64 {
    (polyline_length(pts) / speed.max(1.0)).clamp(0.2, 6.0)
}

// ------------------------------------------------------------------ colour

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Color {
    pub r: f64,
    pub g: f64,
    pub b: f64,
    pub a: f64,
}

impl Color {
    /// RGBA bytes (0...255) for the overlay's pixels.
    pub fn bytes(self) -> [u8; 4] {
        let c = |v: f64| (v.clamp(0.0, 1.0) * 255.0).round() as u8;
        [c(self.r), c(self.g), c(self.b), c(self.a)]
    }
}

/// The default colour of a drawing: the Freefall canopy orange.
pub const DEFAULT_COLOR: Color = Color {
    r: 1.0,
    g: 0x62 as f64 / 255.0,
    b: 0x33 as f64 / 255.0,
    a: 1.0,
};

fn named_rgb(name: &str) -> Option<u32> {
    Some(match name {
        "red" => 0xFF3B30,
        "orange" => 0xFF9500,
        "yellow" => 0xFFCC00,
        "green" => 0x34C759,
        "mint" => 0x00C7BE,
        "teal" => 0x30B0C7,
        "cyan" => 0x32ADE6,
        "blue" => 0x007AFF,
        "indigo" => 0x5856D6,
        "purple" => 0xAF52DE,
        "pink" => 0xFF2D55,
        "brown" => 0xA2845E,
        "gray" => 0x8E8E93,
        "white" => 0xFFFFFF,
        "black" => 0x000000,
        _ => return None,
    })
}

fn comps(v: u32, a: f64) -> Color {
    Color {
        r: ((v >> 16) & 0xFF) as f64 / 255.0,
        g: ((v >> 8) & 0xFF) as f64 / 255.0,
        b: (v & 0xFF) as f64 / 255.0,
        a,
    }
}

/// Colours by name or `#RRGGBB[AA]`. Never fainter than the parser's floor.
pub fn rgba(s: Option<&str>) -> Option<Color> {
    let s = s?.to_ascii_lowercase();
    if let Some(v) = named_rgb(&s) {
        return Some(comps(v, 1.0));
    }
    let hex = s.strip_prefix('#')?;
    if hex.len() != 6 && hex.len() != 8 {
        return None;
    }
    if !is_hex(hex) {
        return None;
    }
    let v = u32::from_str_radix(hex, 16).ok()?;
    if hex.len() == 6 {
        return Some(comps(v, 1.0));
    }
    let alpha = ((v & 0xFF) as u8).max(MIN_ALPHA);
    Some(comps(v >> 8, alpha as f64 / 255.0))
}

impl DrawSpec {
    pub fn color(&self) -> Color {
        rgba(self.color.as_deref()).unwrap_or(DEFAULT_COLOR)
    }

    /// Line width in points: explicit `width`, else 16 for marker, 3.5 for
    /// arrow, stroke and pen, and 3 for everything else.
    pub fn line_width(&self) -> f64 {
        if let Some(w) = self.width {
            return w as f64;
        }
        match self.shape {
            DrawShape::Marker => 16.0,
            DrawShape::Arrow | DrawShape::Stroke | DrawShape::Pen => 3.5,
            _ => 3.0,
        }
    }
}

// ------------------------------------------------------------------ answer text

fn is_format_char(c: char) -> bool {
    matches!(
        c,
        '\u{00AD}'
            | '\u{0600}'..='\u{0605}'
            | '\u{061C}'
            | '\u{06DD}'
            | '\u{070F}'
            | '\u{0890}'..='\u{0891}'
            | '\u{08E2}'
            | '\u{180E}'
            | '\u{200B}'..='\u{200F}'
            | '\u{202A}'..='\u{202E}'
            | '\u{2060}'..='\u{2064}'
            | '\u{2066}'..='\u{206F}'
            | '\u{FEFF}'
            | '\u{FFF9}'..='\u{FFFB}'
            | '\u{110BD}'
            | '\u{110CD}'
            | '\u{13430}'..='\u{1343F}'
            | '\u{1BCA0}'..='\u{1BCA3}'
            | '\u{1D173}'..='\u{1D17A}'
            | '\u{E0001}'
            | '\u{E0020}'..='\u{E007F}'
    )
}

/// What Insert types (`answer.insert` and one `type` line): one line,
/// whitespace collapsed, Unicode control and format characters removed, at
/// most [`lines::MAX_TYPE_CHARS`] characters. None when nothing is left.
/// Copy keeps the exact text.
pub fn for_insert(text: &str) -> Option<String> {
    let words: Vec<String> = text
        .split_whitespace()
        .map(|w| {
            w.chars()
                .filter(|c| !c.is_control() && !is_format_char(*c))
                .collect::<String>()
        })
        .filter(|w| !w.is_empty())
        .collect();
    let t = words.join(" ");
    if t.is_empty() {
        return None;
    }
    Some(t.chars().take(lines::MAX_TYPE_CHARS).collect())
}

/// Plain text for the Copy button: the answer as written.
pub fn plain_answer(text: &str) -> String {
    text.trim_matches(|c: char| c.is_whitespace()).to_string()
}

// ------------------------------------------------------------------ the board

#[derive(Debug, Clone, PartialEq)]
pub struct DrawItem {
    pub id: String,
    pub spec: DrawSpec,
    pub place: DrawPlacement,
    pub start: f64,
    /// When it starts fading; infinite when kept (and for an answer card).
    pub until: f64,
    /// Draw-on time (ink: its pace; shapes: a short stroke-in).
    pub draw_time: f64,
    /// The window it follows, if any.
    pub window: Option<u64>,
    /// Follows an accessibility element (the client re-reads its frame).
    pub on_element: bool,
}

impl DrawItem {
    pub fn new(id: &str, spec: DrawSpec, place: DrawPlacement, start: f64, draw_time: f64) -> DrawItem {
        let until = if spec.keep || spec.shape == DrawShape::Answer {
            f64::INFINITY
        } else {
            start + draw_time + LIFE
        };
        DrawItem {
            id: id.to_string(),
            spec,
            place,
            start,
            until,
            draw_time,
            window: None,
            on_element: false,
        }
    }

    pub fn name(&self) -> Option<&str> {
        self.spec.id.as_deref()
    }

    pub fn keep(&self) -> bool {
        self.until.is_infinite()
    }

    pub fn is_card(&self) -> bool {
        self.spec.shape.is_card()
    }

    pub fn is_answer(&self) -> bool {
        self.spec.shape == DrawShape::Answer
    }

    /// 0...1: fades in, holds, fades out over its last 0.8 s.
    pub fn opacity(&self, t: f64) -> f64 {
        let in_k = ((t - self.start) / FADE_IN).clamp(0.0, 1.0);
        let out_k = if self.until.is_infinite() {
            1.0
        } else {
            ((self.until + FADE_OUT - t) / FADE_OUT).clamp(0.0, 1.0)
        };
        in_k * out_k
    }

    /// 0...1 of the stroke drawn so far (ease-out), 1 with Reduce Motion.
    pub fn progress(&self, t: f64, reduce_motion: bool) -> f64 {
        if reduce_motion || self.draw_time <= 0.0 {
            return 1.0;
        }
        let u = ((t - self.start) / self.draw_time).clamp(0.0, 1.0);
        if self.spec.shape.is_ink() || self.spec.shape == DrawShape::Stroke {
            u
        } else {
            1.0 - (1.0 - u).powi(3)
        }
    }

    pub fn gone(&self, t: f64) -> bool {
        t > self.until + FADE_OUT
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct DrawBoard {
    pub items: Vec<DrawItem>,
    pub max_on_screen: usize,
    pub max_kept: usize,
    next: u64,
}

impl DrawBoard {
    pub fn new() -> DrawBoard {
        DrawBoard {
            items: Vec::new(),
            max_on_screen: MAX_ON_SCREEN,
            max_kept: MAX_KEPT,
            next: 0,
        }
    }

    pub fn kept(&self) -> usize {
        self.items.iter().filter(|i| i.keep()).count()
    }

    pub fn is_empty(&self) -> bool {
        self.items.is_empty()
    }

    pub fn ids(&self) -> Vec<String> {
        self.items.iter().map(|i| i.id.clone()).collect()
    }

    /// The @ids of the drawings on screen, at most 32 (for `draw.event`).
    pub fn names(&self) -> Vec<String> {
        self.items
            .iter()
            .filter_map(|i| i.name().map(str::to_string))
            .take(32)
            .collect()
    }

    /// Add (or replace the drawing with the same @id). Returns the ids of
    /// drawings it pushed out (the oldest ones not kept). `Err` is `draw_limit`.
    pub fn add(&mut self, mut item: DrawItem) -> Result<Vec<String>, String> {
        if item.id.is_empty() {
            self.next += 1;
            item.id = format!("d{:03}", self.next);
        }
        if let Some(name) = item.name().map(str::to_string)
            && let Some(i) = self.items.iter().position(|it| it.name() == Some(name.as_str()))
        {
            let was_kept = self.items[i].keep();
            if item.keep() && !was_kept && self.kept() >= self.max_kept {
                return Err(format!("draw_limit: at most {} kept drawings", self.max_kept));
            }
            self.items[i] = item;
            return Ok(Vec::new());
        }
        if item.keep() && self.kept() >= self.max_kept {
            return Err(format!(
                "draw_limit: at most {} kept drawings; erase some first",
                self.max_kept
            ));
        }
        let mut evicted = Vec::new();
        while self.items.len() >= self.max_on_screen {
            let Some(i) = self.items.iter().position(|it| !it.keep()) else {
                return Err(format!(
                    "draw_limit: {} drawings on screen; clear first",
                    self.max_on_screen
                ));
            };
            evicted.push(self.items.remove(i).id);
        }
        self.items.push(item);
        Ok(evicted)
    }

    pub fn erase_name(&mut self, name: &str) -> Option<DrawItem> {
        let i = self.items.iter().position(|it| it.name() == Some(name))?;
        Some(self.items.remove(i))
    }

    /// The eraser: every drawing whose bounds touch `rect` goes.
    pub fn erase_touching(&mut self, rect: &Rect) -> Vec<DrawItem> {
        let mut hit = Vec::new();
        let mut keep = Vec::with_capacity(self.items.len());
        for it in self.items.drain(..) {
            if it.place.rect.expand(2.0, 2.0).intersects(rect) || rect.contains(it.place.anchor) {
                hit.push(it);
            } else {
                keep.push(it);
            }
        }
        self.items = keep;
        hit
    }

    pub fn dismiss(&mut self, id: &str) -> Option<DrawItem> {
        let i = self.items.iter().position(|it| it.id == id)?;
        Some(self.items.remove(i))
    }

    pub fn dismiss_window(&mut self, window: u64) -> Vec<DrawItem> {
        let mut hit = Vec::new();
        let mut keep = Vec::with_capacity(self.items.len());
        for it in self.items.drain(..) {
            if it.window == Some(window) {
                hit.push(it);
            } else {
                keep.push(it);
            }
        }
        self.items = keep;
        hit
    }

    /// Remove every drawing; returns how many there were.
    pub fn clear(&mut self) -> usize {
        let n = self.items.len();
        self.items.clear();
        n
    }

    pub fn expire(&mut self, at: f64) {
        if self.items.iter().any(|i| i.gone(at)) {
            self.items.retain(|i| !i.gone(at));
        }
    }

    /// A window moved by (dx, dy): its drawings move with it. Returns their ids.
    pub fn move_window(&mut self, window: u64, dx: f64, dy: f64) -> Vec<String> {
        let mut moved = Vec::new();
        for it in &mut self.items {
            if it.window == Some(window) && !it.on_element {
                it.place = it.place.offset(dx, dy);
                moved.push(it.id.clone());
            }
        }
        moved
    }

    pub fn set_place(&mut self, id: &str, place: DrawPlacement) {
        if let Some(it) = self.items.iter_mut().find(|it| it.id == id) {
            it.place = place;
        }
    }
}

impl Default for DrawBoard {
    fn default() -> Self {
        DrawBoard::new()
    }
}

/// True when the drawing's ink would cover part of a password field.
pub fn secure_covers(place: &DrawPlacement, shape: DrawShape, fields: &[[f64; 4]]) -> bool {
    if fields.is_empty() {
        return false;
    }
    let r = match shape {
        DrawShape::Step | DrawShape::Label | DrawShape::Text | DrawShape::Card | DrawShape::Answer => {
            let a = place.anchor;
            Rect::new(a[0] - 14.0, a[1] - 14.0, 28.0, 28.0).union(&place.rect)
        }
        _ => place.rect.expand(4.0, 4.0),
    };
    fields.iter().any(|f| r.intersects(&Rect::new(f[0], f[1], f[2], f[3])))
}

// ------------------------------------------------------------------ layout

pub const CARD_WIDTH: f64 = 260.0;
pub const ANSWER_WIDTH: f64 = 380.0;
pub const ANSWER_MAX_HEIGHT: f64 = 420.0;
pub const CLOSE: f64 = 18.0;
pub const BADGE: f64 = 26.0;
pub const CARD_HEADER: f64 = 20.0;
pub const MARK: f64 = 14.0;
pub const MARK_SPAN: f64 = 18.0;

fn estimate_lines(text: &str, width: f64, char_w: f64, row_h: f64) -> (f64, f64) {
    let per_line = (width / char_w).max(1.0);
    let mut rows = 0usize;
    let mut widest: f64 = 0.0;
    for line in text.split('\n') {
        let n = ((line.chars().count() as f64) / per_line).ceil().max(1.0) as usize;
        rows += n;
        widest = widest.max((line.chars().count() as f64 * char_w).min(width));
    }
    (widest.max(1.0), rows as f64 * row_h)
}

/// A note card's size (up to 280 wide).
pub fn card_size(text: &str) -> (f64, f64) {
    let extra = 28.0 + 8.0;
    let (tw, th) = estimate_lines(text, CARD_WIDTH - extra, 6.6, 16.0);
    (
        (CARD_WIDTH + 20.0).min((tw + extra).max(120.0)),
        th + 22.0 + CARD_HEADER,
    )
}

/// The written answer card's estimated size (up to 420 high).
pub fn answer_size(text: &str) -> (f64, f64) {
    let (_, th) = estimate_lines(text, ANSWER_WIDTH - 28.0, 6.6, 18.0);
    let newlines = text.chars().filter(|c| *c == '\n').count() as f64;
    (ANSWER_WIDTH, (th + 60.0 + 8.0 * newlines).min(ANSWER_MAX_HEIGHT))
}

/// Keep a `size` box near `anchor` inside `bounds` (16 pt margin): to the
/// right of the anchor, else left, else below; then clamped.
pub fn place_card(
    size: (f64, f64),
    anchor: Option<Rect>,
    pointer: [f64; 2],
    bounds: Rect,
    margin: f64,
    top_inset: f64,
) -> Rect {
    let area = Rect::new(
        bounds.min_x() + margin,
        bounds.min_y() + top_inset,
        bounds.w - 2.0 * margin,
        bounds.h - top_inset - margin,
    );
    let mut r;
    if let Some(a) = anchor {
        let right = Rect::new(a.max_x() + 14.0, a.min_y(), size.0, size.1);
        let left = Rect::new(a.min_x() - 14.0 - size.0, a.min_y(), size.0, size.1);
        let below = Rect::new(a.min_x(), a.max_y() + 14.0, size.0, size.1);
        let fits = |c: Rect| area.contains([c.min_x(), c.min_y()]) && area.contains([c.max_x(), c.min_y()]);
        r = [right, left, below].into_iter().find(|c| fits(*c)).unwrap_or(right);
    } else {
        // No target: the top-right corner of the display with the pointer.
        let _ = pointer;
        r = Rect::new(area.max_x() - size.0, area.min_y(), size.0, size.1);
    }
    r.x = r.min_x().clamp(area.min_x(), area.max_x() - size.0);
    r.y = r.min_y().clamp(area.min_y(), (area.max_y() - size.1).max(area.min_y()));
    r
}

/// A label pill's frame, its top centred under `anchor`.
pub fn label_rect(text: &str, icon: Option<&str>, anchor: [f64; 2]) -> Rect {
    let (tw, th) = estimate_lines(text, 280.0, 6.6, 15.0);
    let w = tw + 20.0 + MARK_SPAN + if icon.is_some() { 18.0 } else { 0.0 };
    let h = 22.0_f64.max(th + 8.0);
    Rect::new(anchor[0] - w / 2.0, anchor[1], w, h)
}

/// Where a shape's label goes (the pill's top centre): beside the shape
/// when there is room on the display, else under it, else over it.
pub fn label_anchor(item: &DrawItem, bounds: Option<Rect>) -> [f64; 2] {
    let p = &item.place;
    let lr = label_rect(item.spec.text.as_deref().unwrap_or(""), None, [0.0, 0.0]);
    let (w, h) = (lr.w, lr.h);
    match item.spec.shape {
        DrawShape::Arrow | DrawShape::Line => {
            let a = p.points.first().copied().unwrap_or(p.anchor);
            let b = p.points.last().copied().unwrap_or(p.anchor);
            let up = a[1] <= b[1];
            [a[0], if up { a[1] - h - 8.0 } else { a[1] + 8.0 }]
        }
        DrawShape::Step => {
            let left = [p.anchor[0] - BADGE / 2.0 - 6.0 - w / 2.0, p.anchor[1] - h / 2.0];
            if bounds.map(|b| left[0] - w / 2.0 >= b.min_x() + 8.0).unwrap_or(true) {
                return left;
            }
            [p.anchor[0] + BADGE / 2.0 + 6.0 + w / 2.0, p.anchor[1] - h / 2.0]
        }
        _ => {
            let side = [p.rect.max_x() + 10.0 + w / 2.0, p.rect.mid_y() - h / 2.0];
            if bounds.map(|b| side[0] + w / 2.0 <= b.max_x() - 8.0).unwrap_or(true) {
                return side;
            }
            let below = [p.rect.mid_x(), p.rect.max_y() + 8.0];
            if let Some(b) = bounds
                && below[1] + h + 8.0 > b.max_y()
            {
                return [p.rect.mid_x(), p.rect.min_y() - h - 8.0];
            }
            below
        }
    }
}

/// The close button of a drawing: its top-right corner.
pub fn close_rect(item: &DrawItem) -> Rect {
    let p = &item.place;
    let corner = match item.spec.shape {
        DrawShape::Arrow | DrawShape::Line => p.points.first().copied().unwrap_or(p.anchor),
        DrawShape::Step | DrawShape::Label | DrawShape::Text => [p.anchor[0] + 14.0, p.anchor[1] - 14.0],
        _ => [p.rect.max_x(), p.rect.min_y()],
    };
    Rect::new(corner[0] - CLOSE / 2.0, corner[1] - CLOSE / 2.0, CLOSE, CLOSE)
}

/// The rects of a card or answer card: the card itself, its close button
/// and, for the answer, its Copy and Insert buttons.
#[derive(Debug, Clone, PartialEq)]
pub struct CardLayout {
    pub rect: Rect,
    pub close: Rect,
    pub copy: Option<Rect>,
    pub insert: Option<Rect>,
}

pub fn card_layout(item: &DrawItem, bounds: Rect) -> CardLayout {
    let pointer = item.place.anchor;
    if item.is_answer() {
        let size = answer_size(item.spec.text.as_deref().unwrap_or(""));
        let free = item.spec.nums.is_empty() && item.spec.element.is_none();
        let target = if free {
            None
        } else if item.on_element {
            Some(item.place.rect)
        } else {
            Some(Rect::new(item.place.anchor[0], item.place.anchor[1], 0.0, 0.0))
        };
        let r = place_card(size, target, pointer, bounds, 16.0, 40.0);
        let close = Rect::new(r.max_x() - 14.0 - CLOSE, r.min_y() + 8.0, CLOSE, CLOSE);
        let insert = Rect::new(close.min_x() - 6.0 - 56.0, r.min_y() + 7.0, 56.0, 20.0);
        let copy = Rect::new(insert.min_x() - 6.0 - 48.0, r.min_y() + 7.0, 48.0, 20.0);
        return CardLayout {
            rect: r,
            close,
            copy: Some(copy),
            insert: Some(insert),
        };
    }
    let size = card_size(item.spec.text.as_deref().unwrap_or(""));
    let a = item.place.anchor;
    let near = Rect::new(a[0] - 1.0, a[1] - 1.0, 2.0, 2.0);
    let r = place_card(size, Some(near), pointer, bounds, 8.0, 8.0);
    let close = Rect::new(r.max_x() - 14.0 - CLOSE, r.min_y() + 8.0, CLOSE, CLOSE);
    CardLayout {
        rect: r,
        close,
        copy: None,
        insert: None,
    }
}

/// What is under a point on the drawing layer.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Hit {
    Close(String),
    Copy(String),
    Insert(String),
    Card(String),
    Shape(String),
}

impl Hit {
    pub fn id(&self) -> &str {
        match self {
            Hit::Close(id) | Hit::Copy(id) | Hit::Insert(id) | Hit::Card(id) | Hit::Shape(id) => id,
        }
    }
}

fn solids(item: &DrawItem, bounds: Option<Rect>) -> Vec<Rect> {
    let a = item.place.anchor;
    let text = item.spec.text.as_deref().unwrap_or("");
    match item.spec.shape {
        DrawShape::Step => {
            let mut out = vec![Rect::new(a[0] - 13.0, a[1] - 13.0, 26.0, 26.0)];
            if !text.is_empty() {
                let mut at = label_anchor(item, bounds);
                if item.spec.icon.is_some() {
                    at[0] += 9.0;
                }
                out.push(label_rect(text, item.spec.icon.as_deref(), at));
            }
            out
        }
        DrawShape::Label => vec![label_rect(text, item.spec.icon.as_deref(), a)],
        DrawShape::Text => {
            let (tw, th) = estimate_lines(text, 1000.0, 7.8, 18.0);
            vec![Rect::new(a[0], a[1] - th / 2.0, tw + MARK_SPAN, th)]
        }
        _ => {
            if !text.is_empty() && item.spec.shape.takes_label() {
                vec![label_rect(text, None, label_anchor(item, bounds))]
            } else {
                Vec::new()
            }
        }
    }
}

/// Point to the nearest point of the shape's outline/path (distance), used
/// for the click band around a shape.
fn distance_to_segment(p: [f64; 2], a: [f64; 2], b: [f64; 2]) -> f64 {
    let (dx, dy) = (b[0] - a[0], b[1] - a[1]);
    let len2 = dx * dx + dy * dy;
    let t = if len2 == 0.0 {
        0.0
    } else {
        (((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / len2).clamp(0.0, 1.0)
    };
    let q = [a[0] + dx * t, a[1] + dy * t];
    ((p[0] - q[0]).powi(2) + (p[1] - q[1]).powi(2)).sqrt()
}

fn near_outline(item: &DrawItem, p: [f64; 2], band: f64) -> bool {
    let r = &item.place.rect;
    match item.spec.shape {
        DrawShape::Box | DrawShape::Highlight | DrawShape::Ellipse => {
            let inner = r.expand(band, band);
            let outer = r.inset(band, band);
            inner.contains(p) && !outer.contains(p)
        }
        DrawShape::Circle => {
            let c = r.mid();
            let rad = r.w / 2.0;
            let d = ((p[0] - c[0]).powi(2) + (p[1] - c[1]).powi(2)).sqrt();
            (d - rad).abs() <= band
        }
        DrawShape::Line | DrawShape::Arrow => {
            if item.place.points.len() < 2 {
                return false;
            }
            let a = item.place.points[0];
            let b = *item.place.points.last().unwrap();
            if item.spec.shape == DrawShape::Arrow
                && let Some(ctrl) = arrow_control(a, b, item.spec.straight)
            {
                // Sample the quadratic curve.
                let mut prev = a;
                for i in 1..=16 {
                    let t = i as f64 / 16.0;
                    let u = 1.0 - t;
                    let q = [
                        u * u * a[0] + 2.0 * u * t * ctrl[0] + t * t * b[0],
                        u * u * a[1] + 2.0 * u * t * ctrl[1] + t * t * b[1],
                    ];
                    if distance_to_segment(p, prev, q) <= band {
                        return true;
                    }
                    prev = q;
                }
                return false;
            }
            distance_to_segment(p, a, b) <= band
        }
        DrawShape::Stroke | DrawShape::Pen | DrawShape::Marker => item
            .place
            .points
            .windows(2)
            .any(|seg| distance_to_segment(p, seg[0], seg[1]) <= band),
        _ => false,
    }
}

/// The topmost drawing under a point. Cards take the whole card; shapes
/// only their outline (a 12 pt band), label, badge or close button, so the
/// inside of a box stays click-through for the app under it. `bounds` are
/// the bounds of the display holding `p`.
pub fn hit_test(p: [f64; 2], board: &DrawBoard, now: f64, bounds: Rect) -> Option<Hit> {
    for it in board.items.iter().rev() {
        if it.opacity(now) <= 0.3 {
            continue;
        }
        if it.is_card() {
            let layout = card_layout(it, bounds);
            if layout.close.expand(3.0, 3.0).contains(p) {
                return Some(Hit::Close(it.id.clone()));
            }
            if let Some(copy) = layout.copy
                && copy.contains(p)
            {
                return Some(Hit::Copy(it.id.clone()));
            }
            if let Some(insert) = layout.insert
                && insert.contains(p)
            {
                return Some(Hit::Insert(it.id.clone()));
            }
            if layout.rect.contains(p) {
                return Some(Hit::Card(it.id.clone()));
            }
            continue;
        }
        if close_rect(it).expand(3.0, 3.0).contains(p) {
            return Some(Hit::Close(it.id.clone()));
        }
        let item_bounds = bounds;
        if solids(it, Some(item_bounds)).iter().any(|r| r.contains(p)) {
            return Some(Hit::Shape(it.id.clone()));
        }
        let band = 12.0_f64.max(it.spec.line_width() + 8.0).max(7.5);
        if near_outline(it, p, band) {
            return Some(Hit::Shape(it.id.clone()));
        }
    }
    None
}

// -------------------------------------------------------- displays and panels

/// The display's rectangle in global points.
pub fn display_bounds(d: &DisplayInfo) -> Rect {
    Rect::new(d.origin[0], d.origin[1], d.width_pt, d.height_pt)
}

/// The display's physical rectangle `[left, top, width, height]` in pixels:
/// where its layered overlay window sits (`origin_pt * scale`).
pub fn physical_rect(d: &DisplayInfo) -> [i32; 4] {
    [
        (d.origin[0] * d.scale).round() as i32,
        (d.origin[1] * d.scale).round() as i32,
        (d.width_pt * d.scale).round() as i32,
        (d.height_pt * d.scale).round() as i32,
    ]
}

/// A global point in a display's panel (top-left origin, points).
pub fn panel_local(p: [f64; 2], origin: [f64; 2]) -> [f64; 2] {
    [p[0] - origin[0], p[1] - origin[1]]
}

fn distance_to_rect(p: [f64; 2], r: &Rect) -> f64 {
    let dx = (r.min_x() - p[0]).max(0.0).max(p[0] - r.max_x());
    let dy = (r.min_y() - p[1]).max(0.0).max(p[1] - r.max_y());
    (dx * dx + dy * dy).sqrt()
}

/// The display holding `p`, else the nearest one (None when there is none).
pub fn display_for(p: [f64; 2], displays: &[DisplayInfo]) -> Option<&DisplayInfo> {
    displays.iter().find(|d| display_bounds(d).contains(p)).or_else(|| {
        displays
            .iter()
            .min_by(|a, b| distance_to_rect(p, &display_bounds(a)).total_cmp(&distance_to_rect(p, &display_bounds(b))))
    })
}

/// Keep the part of `r` on `bounds` (a drawing is clipped to each display).
pub fn clip_to(r: &Rect, bounds: &Rect) -> Option<Rect> {
    r.intersection(bounds)
}

/// A drawing touches this display (drawn clipped to its panel).
pub fn on_screen(item: &DrawItem, bounds: &Rect) -> bool {
    item.place.rect.expand(14.0, 14.0).intersects(bounds) || bounds.contains(item.place.anchor)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::protocol::DisplayInfo;

    fn mapping() -> Mapping {
        Mapping {
            region: [0.0, 0.0, 1280.0, 800.0],
            frame: [1280, 800],
        }
    }

    fn bounds() -> Rect {
        Rect::new(0.0, 0.0, 1280.0, 800.0)
    }

    fn spec(line: &str) -> DrawSpec {
        let line = line.trim();
        let end = line.find(char::is_whitespace).unwrap_or(line.len());
        let (verb, rest) = line.split_at(end);
        parse(&verb.to_ascii_lowercase(), rest.trim()).unwrap()
    }

    #[test]
    fn parses_shapes_geometry_and_options() {
        let s = spec("box 100 200 300 120 \"Save\"");
        assert_eq!(s.shape, DrawShape::Box);
        assert_eq!(s.nums, vec![100, 200, 300, 120]);
        assert_eq!(s.text.as_deref(), Some("Save"));
        assert!(!s.keep && s.id.is_none());

        let s = spec("box #3 @save color=red keep width=5");
        assert_eq!(s.shape, DrawShape::Box);
        assert_eq!(s.element, Some(3));
        assert_eq!(s.id.as_deref(), Some("save"));
        assert_eq!(s.color.as_deref(), Some("red"));
        assert!(s.keep);
        assert_eq!(s.width, Some(5));

        let s = spec("arrow 10 20 400 300 \"go\" straight");
        assert!(s.straight);
        assert_eq!(s.text.as_deref(), Some("go"));

        let s = spec("step 4 100 200 \"Fourth\"");
        assert_eq!(s.step, Some(4));
        assert_eq!(s.nums, vec![100, 200]);

        let s = spec("pen 10 10 5 0 0 5 speed=fast");
        assert_eq!(s.nums, vec![10, 10, 5, 0, 0, 5]);
        assert_eq!(s.speed, Some(1600));

        let s = spec("marker 10 10 0 40 width=20");
        assert_eq!(s.shape, DrawShape::Marker);
        assert_eq!(s.width, Some(20));

        let s = spec("erase @old");
        assert_eq!(s.shape, DrawShape::Erase);
        assert_eq!(s.id.as_deref(), Some("old"));

        let s = spec("answer The menu is at the top");
        assert_eq!(s.shape, DrawShape::Answer);
        assert_eq!(s.text.as_deref(), Some("The menu is at the top"));

        let s = spec("answer \"# Title\\n\\n- one\\n- two\" color=#ff3b30aa");
        assert!(s.text.unwrap().contains("# Title"));
        assert_eq!(s.color.as_deref(), Some("#ff3b30aa"));

        for alias in ["rect 1 2 30 40", "rectangle 1 2 30 40"] {
            assert_eq!(spec(alias).shape, DrawShape::Box, "{alias}");
        }
        assert_eq!(spec("oval 1 2 30 40").shape, DrawShape::Ellipse);
        assert_eq!(spec("polyline 1 2 3 4").shape, DrawShape::Stroke);
        assert_eq!(spec("highlighter 1 2 3 4").shape, DrawShape::Marker);
        assert_eq!(spec("badge 2 10 20").shape, DrawShape::Step);
        assert_eq!(spec("eraser @a").shape, DrawShape::Erase);
        assert_eq!(spec("callout 10 20 \"Hi\"").shape, DrawShape::Card);
        assert_eq!(spec("highlight 1 2 30 40").shape, DrawShape::Highlight);
    }

    #[test]
    fn rejects_bad_draw_lines() {
        for (line, want) in [
            ("box 1 2 3", "box needs X Y W H or #N"),
            ("box 1 2 0 40", "box needs positive W H"),
            ("circle 10 10 0", "circle needs a positive R"),
            ("line 10 10 10 10", "line needs two different points"),
            ("stroke 1 2 3", "stroke needs 2-48 points: X1 Y1 X2 Y2 ..."),
            ("pen 1 2", "pen needs X Y then 1-64 moves DX DY"),
            ("step 100 10 20", "step number must be 1-99"),
            ("box #0 1 2 3", "no element #0 in the table"),
            ("pen #1", "pen takes coordinates, not #N"),
            ("label 10 20", "label needs X Y \"text\" or #N \"text\""),
            ("card 10 20 \"Hi\" keep=1", "unknown card option 'keep=1'"),
            ("text 10 20 \"\"", "text needs text"),
            ("erase 1 2 3 4 extra", "unknown erase option 'extra'"),
            ("answer \"\"", "answer needs text"),
            ("box 1 2 3 4 color=chartreuse", "unknown color 'chartreuse'"),
            ("box 1 2 3 4 color=#ff3b3001", "nearly invisible"),
            ("box 1 2 3 4 icon=star", "unknown box option 'icon=star'"),
        ] {
            let line = line.trim();
            let end = line.find(char::is_whitespace).unwrap_or(line.len());
            let (verb, rest) = line.split_at(end);
            let err = parse(&verb.to_ascii_lowercase(), rest.trim()).unwrap_err();
            assert!(err.contains(want), "{line}: {err}");
        }
        for line in ["box \"unterminated", "box 1 2 30 40 \"a\u{7}b\""] {
            let end = line.find(char::is_whitespace).unwrap();
            let (verb, rest) = line.split_at(end);
            assert!(parse(verb, rest.trim()).is_err(), "{line}");
        }
        // Text that asks for a password is never drawn.
        assert!(parse("label", "100 200 \"Enter your password\"").is_err());
        assert!(parse("card", "100 200 \"Enter your password to continue\"").is_err());
        assert!(parse("label", "100 200 \"What is your PIN?\"").is_err());
        assert!(parse("label", "100 200 \"Read out the verification code\"").is_err());
        assert!(parse("label", "100 200 \"Enter the save name\"").is_ok());
        // Refused icons and ids.
        assert!(parse("step", "1 100 200 icon=apple.logo").is_err());
        assert!(parse("box", "1 2 3 4 @bad id!").is_err());
        // An arrow does not take `straight` unless it is one.
        assert!(parse("box", "1 2 3 4 straight").is_err());
        // Bounds against the frame.
        let m = mapping();
        let s = parse("box", "1250 700 100 50").unwrap();
        assert_eq!(
            check_bounds(&s, m.frame[0] as i64, m.frame[1] as i64),
            Err("box 1250,700 100x50 runs outside screenshot".into())
        );
        let s = parse("circle", "1280 10 5").unwrap();
        assert_eq!(
            check_bounds(&s, 1280, 800),
            Err("circle centre 1280,10 outside screenshot".into())
        );
        let s = parse("circle", "640 400 1500").unwrap();
        assert_eq!(
            check_bounds(&s, 1280, 800),
            Err("circle R larger than the screenshot".into())
        );
        let s = parse("pen", "10 10 1300 0").unwrap();
        assert_eq!(
            check_bounds(&s, 1280, 800),
            Err("pen runs outside screenshot at 1310,10".into())
        );
    }

    #[test]
    fn strips_links_and_flattens_the_answer_for_insert() {
        assert_eq!(
            strip_links("See [the docs](https://example.com/a) and <https://example.com/b>."),
            "See the docs and https://example.com/b."
        );
        assert_eq!(strip_links("a < b > c"), "a < b > c");
        assert_eq!(
            for_insert("  Hello\n\n  world\u{200B}!\t ").as_deref(),
            Some("Hello world!")
        );
        assert_eq!(for_insert("\u{200b} \n"), None);
        assert_eq!(for_insert("hi\u{202e}there").as_deref(), Some("hithere"));
        assert_eq!(plain_answer("  keep\n this  "), "keep\n this");
        // The text drawn on a card never keeps live links.
        let s = parse("card", "100 200 \"See [docs](https://a.b)\"").unwrap();
        assert_eq!(s.text.as_deref(), Some("See docs"));
    }

    #[test]
    fn places_shapes_on_the_frame_and_on_elements() {
        let m = mapping();
        let s = spec("box 100 200 300 120");
        let p = place(&s, Some(&m), None, None).unwrap();
        // toGlobal is the pixel centre; the box starts at its corner.
        let half = 0.5;
        assert!((p.rect.x - (100.5 - half)).abs() < 1e-9);
        assert!((p.rect.y - (200.5 - half)).abs() < 1e-9);
        assert!((p.rect.w - 300.0).abs() < 1e-9);
        assert!((p.rect.h - 120.0).abs() < 1e-9);

        let s = spec("circle 100 200 50");
        let p = place(&s, Some(&m), None, None).unwrap();
        assert!((p.rect.w - 100.0).abs() < 1e-9);
        assert!((p.rect.x - 50.5).abs() < 1e-9);

        let s = spec("arrow 100 100 300 300");
        let p = place(&s, Some(&m), None, None).unwrap();
        assert_eq!(p.points.len(), 2);
        assert_eq!(p.anchor, p.points[0]);

        let el = Rect::new(100.0, 100.0, 200.0, 80.0);
        let p = place(&spec("box #1"), Some(&m), Some(el), Some(bounds())).unwrap();
        assert_eq!(p.rect, el.expand(4.0, 4.0));
        let p = place(&spec("label #1 \"Save\""), Some(&m), Some(el), Some(bounds())).unwrap();
        assert_eq!(p.rect, el);
        assert_eq!(p.anchor, [200.0, 186.0]);
        let p = place(&spec("answer #1 \"Done\""), Some(&m), Some(el), Some(bounds())).unwrap();
        assert_eq!(p.anchor, [312.0, 100.0]);
        let p = place(&spec("circle #1"), Some(&m), Some(el), Some(bounds())).unwrap();
        let r = (200.0_f64 * 200.0 + 80.0 * 80.0).sqrt() / 2.0 + 4.0;
        assert!((p.rect.w - 2.0 * r).abs() < 1e-9);
        let p = place(&spec("step 2 #1"), Some(&m), Some(el), Some(bounds())).unwrap();
        assert_eq!(p.anchor, [96.0, 140.0]);
        let p = place(&spec("arrow #1"), Some(&m), Some(el), Some(bounds())).unwrap();
        assert_eq!(p.points.len(), 2);
        assert!(bounds().contains(p.points[0]));
        assert!(el.expand(8.0, 8.0).contains(p.points[1]));
        // An arrow to an element with no room to its upper left comes from
        // another corner, still inside the display.
        let corner = Rect::new(0.0, 0.0, 100.0, 60.0);
        let (a, _) = arrow_to_element(&corner, Some(bounds()), 90.0);
        assert!(bounds().inset(12.0, 12.0).contains(a));

        // A free answer waits for the client to pick its place.
        assert!(place(&spec("answer \"Hi\""), Some(&m), None, None).is_none());
        // Ink points are absolute.
        let s = spec("pen 100 100 10 0 0 10");
        let p = place(&s, Some(&m), None, None).unwrap();
        assert_eq!(p.points.len(), 3);
        assert!((p.points[2][0] - 110.5).abs() < 1e-9);
        assert!((p.points[2][1] - 110.5).abs() < 1e-9);
        assert!((p.rect.x - 100.5).abs() < 1e-9);
    }

    #[test]
    fn mixed_dpi_displays_clip_and_place_panels() {
        let d = |id, origin, w, h, scale| DisplayInfo {
            id,
            origin,
            width_pt: w,
            height_pt: h,
            scale,
        };
        let ds = [
            d(1, [0.0, 0.0], 1280.0, 800.0, 1.0),
            d(2, [1280.0, 0.0], 1280.0, 800.0, 1.5),
        ];
        // Physical window rects put each panel on its monitor's pixel grid,
        // including the negative-origin left monitor case.
        assert_eq!(physical_rect(&ds[0]), [0, 0, 1280, 800]);
        assert_eq!(physical_rect(&ds[1]), [1920, 0, 1920, 1200]);
        let neg = d(3, [-1280.0, 0.0], 1280.0, 800.0, 1.25);
        assert_eq!(physical_rect(&neg), [-1600, 0, 1600, 1000]);
        // A point on display 2 is local to display 2's panel.
        let hit = display_for([1400.0, 100.0], &ds).unwrap();
        assert_eq!(hit.id, 2);
        assert_eq!(panel_local([1400.0, 100.0], hit.origin), [120.0, 100.0]);
        // A point off every display goes to the nearest.
        assert_eq!(display_for([3000.0, 100.0], &ds).unwrap().id, 2);
        assert_eq!(display_for([-100.0, 100.0], &ds).unwrap().id, 1);
        assert!(display_for([0.0, 0.0], &[]).is_none());
        // A drawing crossing the seam is clipped to each display.
        let r = Rect::new(1200.0, 500.0, 200.0, 100.0);
        let c1 = clip_to(&r, &display_bounds(&ds[0])).unwrap();
        let c2 = clip_to(&r, &display_bounds(&ds[1])).unwrap();
        assert_eq!(c1, Rect::new(1200.0, 500.0, 80.0, 100.0));
        assert_eq!(c2, Rect::new(1280.0, 500.0, 120.0, 100.0));

        // A card placed on display 2 stays inside display 2's points, and
        // its buttons are laid out in local points the same way.
        let item = DrawItem::new(
            "a",
            spec("answer \"A long answer from Freefall.\""),
            DrawPlacement::new(Rect::new(1300.0, 100.0, 0.0, 0.0), Vec::new(), Some([1300.0, 100.0])),
            0.0,
            0.45,
        );
        let display2 = display_bounds(&ds[1]);
        let layout = card_layout(&item, display2);
        assert!(layout.rect.min_x() >= 1296.0 && layout.rect.max_x() <= display2.max_x() - 16.0 + 1e-9);
        assert!(layout.copy.is_some() && layout.insert.is_some());
        assert!(
            layout.close.min_x() < layout.rect.max_x()
                && layout.copy.unwrap().max_x() <= layout.insert.unwrap().min_x() - 6.0 + 1e-9
        );
    }

    #[test]
    fn the_board_keeps_its_limits_and_fades() {
        let mut board = DrawBoard::new();
        let add = |board: &mut DrawBoard, id: &str, shape: &str, keep: bool, t: f64| {
            let mut s = spec(shape);
            s.id = Some(id.into());
            s.keep = keep;
            board.add(DrawItem::new(
                "",
                s,
                DrawPlacement::new(Rect::new(10.0, 10.0, 20.0, 20.0), Vec::new(), None),
                t,
                0.45,
            ))
        };
        let mut ids = Vec::new();
        for i in 0..MAX_ON_SCREEN {
            let evicted = add(&mut board, &format!("k{i}"), "box 10 10 20 20", false, 0.0).unwrap();
            assert!(evicted.is_empty());
            ids.push(board.items.last().unwrap().id.clone());
        }
        // The 25th pushes the oldest one not kept out.
        let evicted = add(&mut board, "last", "box 10 10 20 20", false, 0.0).unwrap();
        assert_eq!(evicted, vec![ids[0].clone()]);
        assert_eq!(board.items.len(), MAX_ON_SCREEN);

        // Kept drawings do not fade, and at most 8 are kept.
        for i in 0..MAX_KEPT {
            add(&mut board, &format!("keep{i}"), "box 10 10 20 20", true, 0.0).unwrap();
        }
        let err = add(&mut board, "keep8", "box 10 10 20 20", true, 0.0).unwrap_err();
        assert!(err.contains("draw_limit: at most 8 kept drawings"), "{err}");
        // Replacing an @id takes no new slot and keeps the list order.
        let n = board.items.len();
        add(&mut board, "keep0", "box 12 12 30 30", true, 1.0).unwrap();
        assert_eq!(board.items.len(), n);
        // A normal drawing fades after its life; an answer stays.
        let item = DrawItem::new(
            "x",
            spec("box 10 10 20 20"),
            DrawPlacement::new(Rect::new(10.0, 10.0, 20.0, 20.0), Vec::new(), None),
            1.0,
            0.45,
        );
        assert_eq!(item.until, 1.0 + 0.45 + LIFE);
        assert!((item.opacity(1.0) - 0.0).abs() < 1e-9);
        assert!((item.opacity(1.0 + FADE_IN) - 1.0).abs() < 1e-9);
        assert!((item.progress(1.0 + 0.225, false) - 0.875).abs() < 1e-9, "ease-out");
        assert_eq!(item.progress(1.0, true), 1.0);
        assert!(!item.gone(item.until));
        assert!(item.gone(item.until + FADE_OUT + 0.01));
        let answer = DrawItem::new(
            "a",
            spec("answer \"Hi\""),
            DrawPlacement::new(Rect::new(0.0, 0.0, 0.0, 0.0), Vec::new(), Some([0.0, 0.0])),
            0.0,
            0.45,
        );
        assert!(answer.keep() && answer.until.is_infinite());

        // Erase by name and by rect.
        let mut b = DrawBoard::new();
        let mut s = spec("box 100 100 200 100 @one");
        s.id = Some("one".into());
        b.add(DrawItem::new(
            "",
            s,
            place(&spec("box 100 100 200 100"), Some(&mapping()), None, None).unwrap(),
            0.0,
            0.45,
        ))
        .unwrap();
        b.add(DrawItem::new(
            "",
            spec("box 600 600 20 20"),
            place(&spec("box 600 600 20 20"), Some(&mapping()), None, None).unwrap(),
            0.0,
            0.45,
        ))
        .unwrap();
        assert!(b.erase_name("nope").is_none());
        assert_eq!(b.erase_touching(&Rect::new(90.0, 190.0, 10.0, 10.0)).len(), 1);
        assert_eq!(b.items.len(), 1);
        assert_eq!(b.erase_touching(&Rect::new(610.0, 610.0, 5.0, 5.0)).len(), 1);
        assert!(b.is_empty());
        assert_eq!(b.clear(), 0);
    }

    #[test]
    fn secure_fields_and_hit_testing() {
        let field = [200.0, 200.0, 300.0, 40.0];
        let inside = DrawPlacement::new(Rect::new(100.0, 180.0, 500.0, 100.0), Vec::new(), None);
        assert!(secure_covers(&inside, DrawShape::Box, &[field]));
        let away = DrawPlacement::new(Rect::new(900.0, 600.0, 50.0, 50.0), Vec::new(), None);
        assert!(!secure_covers(&away, DrawShape::Box, &[field]));
        // Step/label/card cover their anchor plus their box.
        let label = DrawPlacement::new(Rect::new(900.0, 600.0, 10.0, 10.0), Vec::new(), Some([200.0, 200.0]));
        assert!(secure_covers(&label, DrawShape::Label, &[field]));
        assert!(!secure_covers(&label, DrawShape::Box, &[field]));

        // A box is click-through inside; its outline and close button take
        // a click. A card takes the whole card.
        let mut board = DrawBoard::new();
        let m = mapping();
        board
            .add(DrawItem::new(
                "",
                spec("box 100 100 300 200"),
                place(&spec("box 100 100 300 200"), Some(&m), None, None).unwrap(),
                0.0,
                0.45,
            ))
            .unwrap();
        let b = bounds();
        assert!(
            hit_test([250.0, 200.0], &board, 1.0, b).is_none(),
            "inside is click-through"
        );
        assert_eq!(
            hit_test([100.0, 200.0], &board, 1.0, b),
            Some(Hit::Shape(board.items[0].id.clone()))
        );
        let cr = close_rect(&board.items[0]);
        assert_eq!(
            hit_test(cr.mid(), &board, 1.0, b),
            Some(Hit::Close(board.items[0].id.clone()))
        );
        // While fading out below 0.3 it takes no click.
        assert!(hit_test([100.0, 200.0], &board, board.items[0].until + 0.6, b).is_none());

        let mut board = DrawBoard::new();
        let item = DrawItem::new(
            "",
            spec("answer \"The answer is 42.\""),
            DrawPlacement::new(Rect::new(0.0, 0.0, 0.0, 0.0), Vec::new(), Some([50.0, 50.0])),
            0.0,
            0.45,
        );
        let layout = card_layout(&item, b);
        board.add(item).unwrap();
        let id = board.items[0].id.clone();
        assert_eq!(hit_test(layout.rect.mid(), &board, 1.0, b), Some(Hit::Card(id.clone())));
        assert_eq!(
            hit_test(layout.close.mid(), &board, 1.0, b),
            Some(Hit::Close(id.clone()))
        );
        assert_eq!(
            hit_test(layout.copy.unwrap().mid(), &board, 1.0, b),
            Some(Hit::Copy(id.clone()))
        );
        assert_eq!(
            hit_test(layout.insert.unwrap().mid(), &board, 1.0, b),
            Some(Hit::Insert(id.clone()))
        );
    }

    #[test]
    fn colours_and_ink_pacing() {
        let red = rgba(Some("red")).unwrap();
        assert_eq!(red.bytes(), [0xFF, 0x3B, 0x30, 0xFF]);
        let half = rgba(Some("#007aff80")).unwrap();
        assert_eq!(half.bytes(), [0x00, 0x7A, 0xFF, 0x80]);
        // Never fainter than the floor.
        assert_eq!(rgba(Some("#00000001")).unwrap().bytes()[3], MIN_ALPHA);
        assert!(rgba(Some("chartreuse")).is_none());
        assert_eq!(spec("box 1 2 3 4").color().bytes(), DEFAULT_COLOR.bytes());
        assert_eq!(spec("marker 1 2 3 4").line_width(), 16.0);
        assert_eq!(spec("arrow 1 2 3 4").line_width(), 3.5);
        assert_eq!(spec("box 1 2 3 4").line_width(), 3.0);

        let pts = [[0.0, 0.0], [30.0, 40.0], [100.0, 40.0]];
        assert_eq!(polyline_length(&pts), 120.0);
        let mid = polyline_point(&pts, 0.5).unwrap();
        assert!((mid[0] - 40.0).abs() < 1e-9 && (mid[1] - 40.0).abs() < 1e-9);
        assert_eq!(
            polyline_duration(&pts, 700.0),
            0.2_f64.max(120.0 / 700.0).clamp(0.2, 6.0)
        );
        assert_eq!(polyline_duration(&pts, 1.0), 6.0);
        assert_eq!(smooth_segments(&pts).len(), 2);
        // A curved arrow bends up the screen; straight has no control point.
        let c = arrow_control([0.0, 100.0], [100.0, 100.0], false).unwrap();
        assert!(c[1] < 100.0);
        assert!(arrow_control([0.0, 100.0], [100.0, 100.0], true).is_none());
        let angle = head_angle([0.0, 0.0], [10.0, 0.0], None);
        let (h1, h2) = head_corners([10.0, 0.0], angle, 14.0);
        assert!(h1[0] < 10.0 && h2[0] < 10.0);
    }
}
