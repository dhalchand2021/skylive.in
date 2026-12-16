//! Guidance in global coordinates. Headless clients report marks as JSON;
//! desktop clients can render the same marks, clipped to the capture scope.

use serde::Serialize;
use crate::lines::Line;
use crate::plan::Mapping;
use crate::protocol::{InkDraw, InkShape};

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct GuideMark {
    pub kind: String,
    pub rect: Option<[f64; 4]>,
    pub point: Option<[f64; 2]>,
    pub label: Option<String>,
    pub color: Option<String>,
    pub clip: Vec<[f64; 4]>,
    pub until: f64,
}

impl GuideMark {
    pub fn clear(now: f64) -> Self {
        Self { kind: "clear".into(), rect: None, point: None, label: None, color: None, clip: Vec::new(), until: now }
    }
}

pub fn line_mark(line: &Line, mapping: Option<Mapping>, clip: Vec<[f64; 4]>, now: f64) -> Result<GuideMark, String> {
    if matches!(line, Line::ClearInk) { return Ok(GuideMark::clear(now)); }
    let m = mapping.ok_or("no_frame_mapping")?;
    let p = |x, y| m.to_global(x, y).map(|(x, y)| [x, y]);
    let mut mark = GuideMark { clip, until: now + 6.0, ..GuideMark::clear(now) };
    match line {
        Line::PointAt { x, y, label } => {
            let [x, y] = p(*x, *y)?;
            mark.kind = "point".into();
            mark.point = Some([x, y]);
            mark.rect = Some([x, y, 0.0, 0.0]);
            mark.label = label.clone();
        }
        Line::Circle { x, y, r } => {
            let [x, y] = p(*x, *y)?;
            let radius = *r as f64 * m.region[2] / f64::from(m.frame[0]);
            mark.kind = "circle".into();
            mark.point = Some([x, y]);
            mark.rect = Some([x - radius, y - radius, 2.0 * radius, 2.0 * radius]);
        }
        Line::Arrow { x1, y1, x2, y2 } => {
            let [x1, y1] = p(*x1, *y1)?;
            let [x2, y2] = p(*x2, *y2)?;
            mark.kind = "arrow".into();
            mark.rect = Some([x1, y1, x2 - x1, y2 - y1]);
            mark.point = Some([x2, y2]);
        }
        Line::Highlight { x, y, w, h } => {
            let [x1, y1] = p(*x, *y)?;
            let [x2, y2] = p(x.checked_add(w - 1).ok_or("bad_command: rectangle overflow")?, y.checked_add(h - 1).ok_or("bad_command: rectangle overflow")?)?;
            mark.kind = "highlight".into();
            mark.rect = Some([x1, y1, x2 - x1, y2 - y1]);
        }
        _ => return Err("bad_command: not a guidance line".into()),
    }
    Ok(mark)
}

pub fn wire_mark(ink: &InkDraw, mapping: Option<Mapping>, clip: Vec<[f64; 4]>, now: f64) -> Result<GuideMark, String> {
    if ink.shape == InkShape::Clear { return Ok(GuideMark::clear(now)); }
    let m = mapping.ok_or("no_frame_mapping")?;
    let number = |key: &str, default: f64| -> Result<f64, String> {
        match ink.params.get(key) {
            None => Ok(default),
            Some(v) => v.as_f64().filter(|n| n.is_finite()).ok_or_else(|| format!("bad ink parameter {key}")),
        }
    };
    let x = number("x", 0.0)?;
    let y = number("y", 0.0)?;
    let w = number("w", number("r", 20.0)? * 2.0)?;
    let h = number("h", w)?;
    if w < 0.0 || h < 0.0 || x < 0.0 || y < 0.0 || x >= f64::from(m.frame[0]) || y >= f64::from(m.frame[1]) {
        return Err("bad ink geometry".into());
    }
    let sx = m.region[2] / f64::from(m.frame[0]);
    let sy = m.region[3] / f64::from(m.frame[1]);
    let gx = m.region[0] + (x + 0.5) * sx;
    let gy = m.region[1] + (y + 0.5) * sy;
    let kind = match ink.shape { InkShape::Circle => "circle", InkShape::Rect => "rect", InkShape::Arrow => "arrow", InkShape::Line => "line", InkShape::Text => "text", InkShape::Clear => unreachable!() };
    if matches!(ink.shape, InkShape::Arrow | InkShape::Line) && ink.params.contains_key("x2") {
        let (x2, y2) = m.to_global(number("x2", 0.0)? as i64, number("y2", 0.0)? as i64)?;
        return Ok(GuideMark {
            kind: kind.into(), rect: Some([gx, gy, x2 - gx, y2 - gy]), point: Some([x2, y2]),
            label: ink.params.get("text").and_then(|v| v.as_str()).map(str::to_string),
            color: ink.color.clone(), clip, until: now + ink.ttl_ms.unwrap_or(1200).min(3_600_000) as f64 / 1000.0,
        });
    }
    Ok(GuideMark {
        kind: kind.into(), rect: Some([gx, gy, w * sx, h * sy]),
        point: None, label: ink.params.get("text").and_then(|v| v.as_str()).map(str::to_string),
        color: ink.color.clone(), clip, until: now + ink.ttl_ms.unwrap_or(1200).min(3_600_000) as f64 / 1000.0,
    })
}
