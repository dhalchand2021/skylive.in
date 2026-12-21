//! The on-screen companion: the Drop beside the pointer and, while a task
//! runs, the label pill (or interactive ConfirmPill) under it, plus optional
//! SpeechBubble beside it, as the macOS overlay draws them (`BuddyViews.swift`).

use super::draw::{Align, Glyph, Hit, Measure, Op, Paint, Rect, Scene, mix_rgba};
use super::model::{Bubble, ConfirmPending};
use super::theme::{BuddyState, Font, Palette, Rgba, buddy, radius};

pub const WIDTH: f32 = 520.0;
pub const HEIGHT: f32 = 136.0;
/// Where the Drop's box sits in the window.
pub const DROP_BOX: (f32, f32) = (WIDTH / 2.0 - 16.0, 22.0);
/// The Drop's tip (its hotspot) in window coordinates.
pub const TIP: (f32, f32) = (DROP_BOX.0 + buddy::TIP.0, DROP_BOX.1 + buddy::TIP.1);

/// Where the window goes so the tip rests beside the pointer (both in DIPs).
pub fn origin_for_pointer(px: f32, py: f32) -> (f32, f32) {
    (px + buddy::REST_OFFSET.0 - TIP.0, py + buddy::REST_OFFSET.1 - TIP.1)
}

/// Does the companion follow the pointer in this state? Not while it works
/// or waits, so its pill (Stop / Confirm buttons) can be reached, as on macOS.
pub fn follows(s: BuddyState) -> bool {
    !matches!(s, BuddyState::Working | BuddyState::Waiting)
}

/// Simple layout entry point (kept for unit tests).
pub fn layout(
    state: BuddyState,
    text: &str,
    t: f64,
    clock: f64,
    p: &Palette,
    ms: &dyn Measure,
    hover_stop: bool,
) -> Scene {
    layout_full(
        state,
        text,
        None,
        None,
        0.0,
        None,
        t,
        clock,
        p,
        ms,
        hover_stop.then_some(Hit::Stop),
    )
}

/// Apply a tiny sub-pixel DIP offset (`[-0.5/scale, +0.5/scale]`) to the Drop
/// and its aura while gliding so 60 FPS motion stays silky without softening
/// stationary pill typography.
pub fn offset_drop(scene: &mut Scene, dx: f32, dy: f32) {
    if dx == 0.0 && dy == 0.0 {
        return;
    }
    for op in &mut scene.ops {
        match op {
            Op::Drop { x, y, .. } | Op::DropAura { x, y, .. } => {
                *x += dx;
                *y += dy;
            }
            _ => {}
        }
    }
}

/// Duration of the companion click ripple ring in seconds.
pub const CLICK_RIPPLE_S: f64 = 0.45;

/// Full companion layout with optional `ConfirmPill`, `SpeechBubble`, live `mic_level`,
/// and click ripple age (seconds since the latest click/press action).
#[allow(clippy::too_many_arguments)]
pub fn layout_full(
    state: BuddyState,
    text: &str,
    confirm: Option<&ConfirmPending>,
    bubble: Option<&Bubble>,
    mic_level: f32,
    click_ripple_age: Option<f64>,
    t: f64,
    clock: f64,
    p: &Palette,
    ms: &dyn Measure,
    hover: Option<Hit>,
) -> Scene {
    let mut s = Scene {
        width: WIDTH,
        height: HEIGHT,
        ..Scene::default()
    };
    let (bx, by) = DROP_BOX;
    let (cx, cy) = (bx + 16.0, by + 16.0);
    // Idle breathing 2 s after the last change.
    let breath = if t > 2.0 {
        ((1.0 - (2.0 * std::f64::consts::PI * (t - 2.0) / buddy::BREATH_PERIOD).cos()) / 2.0) as f32
    } else {
        0.0
    };
    if state == BuddyState::Listening {
        let lv = if mic_level > 0.01 {
            mic_level.clamp(0.0, 1.0)
        } else {
            (0.5 + 0.5 * (clock * 5.0).sin()) as f32 * 0.4
        };
        s.circle(
            cx,
            cy,
            11.0 * (1.0 + lv * 0.9),
            None,
            Some((p.canopy.opacity(0.42 + 0.25 * lv), 1.6)),
        );
        s.circle(
            cx,
            cy,
            11.0 * (1.3 + lv * 1.3),
            None,
            Some((p.canopy.opacity(0.16 + 0.14 * lv), 1.2)),
        );
    }
    if state == BuddyState::Done && t < 0.6 {
        let b = (t / 0.6) as f32;
        let ease = 1.0 - (1.0 - b).powi(3);
        s.circle(
            cx,
            cy,
            11.0 * (0.65 + 1.55 * ease),
            None,
            Some((p.landed.opacity(0.55 * (1.0 - b)), 2.2 * (1.0 - 0.45 * b))),
        );
    }
    if let Some(age) = click_ripple_age
        && (0.0..CLICK_RIPPLE_S).contains(&age)
    {
        let prog = (age / CLICK_RIPPLE_S) as f32;
        let ease = 1.0 - (1.0 - prog).powi(3);
        let fade = (1.0 - prog) * (1.0 - prog);
        let (tx, ty) = TIP;
        s.circle(
            tx,
            ty,
            4.0 + 18.5 * ease,
            None,
            Some((p.canopy.opacity(0.72 * fade), 2.1 - 0.9 * prog)),
        );
        s.circle(tx, ty, 2.2 + 9.8 * ease, Some(p.canopy.opacity(0.24 * fade)), None);
    }
    // Error: one shake, 6 DIPs, 0.4 s.
    let shake = if state == BuddyState::Error && t < 0.4 {
        (6.0 * (t / 0.4 * 3.0 * 2.0 * std::f64::consts::PI).sin() * (1.0 - t / 0.4)) as f32
    } else {
        0.0
    };
    let grow = 1.0 + 0.035 * breath;
    let size = buddy::SIZE * grow;
    let drop_x = bx + shake - (size - buddy::SIZE) * (16.0 / 28.0);
    let drop_y = by - 1.5 * breath - (size - buddy::SIZE) * (16.0 / 28.0);

    let (glow, blur, dy) = match state {
        BuddyState::Waiting | BuddyState::Paused => (p.hold.opacity(0.42), 7.5, 4.0),
        BuddyState::Error => (p.cutaway.opacity(0.40), 7.0, 4.0),
        BuddyState::Working => {
            let pulse = (clock * 3.2).sin() as f32;
            (p.canopy.opacity(0.50 + 0.06 * pulse), 9.5 + 1.2 * pulse, 5.0)
        }
        BuddyState::Done if t < 1.2 => {
            let mix = (t / 1.2) as f32;
            (mix_rgba(p.landed, p.canopy, mix).opacity(0.42), 7.5, 4.0)
        }
        _ => (p.canopy.opacity(0.36), 6.5, 4.0),
    };
    s.push(Op::DropAura {
        x: drop_x,
        y: drop_y,
        size,
        color: glow,
        blur,
        dy,
    });
    s.push(Op::Drop {
        x: drop_x,
        y: drop_y,
        size,
        state,
        shimmer: (state == BuddyState::Thinking).then(|| ((clock % 1.1) / 1.1) as f32),
    });

    if confirm.is_none()
        && let Some(b) = bubble
        && b.opacity(clock) > 0.02
    {
        speech_bubble(&mut s, b, clock, p, ms, cx + 24.0, cy);
    }

    if let Some(c) = confirm {
        confirm_pill(&mut s, c, p, ms, cx, cy + buddy::PILL_GAP + 18.0, hover);
    } else if state != BuddyState::Idle && !text.is_empty() {
        pill(
            &mut s,
            state,
            text,
            clock,
            p,
            ms,
            cx,
            cy + buddy::PILL_GAP + 15.0,
            hover == Some(Hit::Stop),
        );
    }
    s
}

/// Countdown ring + summary + "in N s" + Cancel / Do it now (1:1 `ConfirmPill`).
#[allow(clippy::too_many_arguments)]
fn confirm_pill(
    s: &mut Scene,
    c: &ConfirmPending,
    p: &Palette,
    ms: &dyn Measure,
    cx: f32,
    cy: f32,
    hover: Option<Hit>,
) {
    let secs = c.remaining.ceil().max(0.0) as u32;
    let in_s = format!("in {secs} s");
    let cancel_w = ms.width("Cancel", Font::LABEL).ceil() + 18.0;
    let now_w = ms.width("Do it now", Font::LABEL).ceil() + 18.0;
    let in_w = ms.width(&in_s, Font::CALLOUT).ceil() + 2.0;
    let fixed = 6.0 + 22.0 + 8.0 + 8.0 + in_w + 8.0 + 1.0 + 8.0 + cancel_w + 6.0 + now_w + 6.0;
    let max_sum = (WIDTH - 16.0 - fixed).max(60.0);
    let sum_w = ms.width(&c.summary, Font::LABEL).ceil().min(max_sum);
    let w = (fixed + sum_w).min(WIDTH - 8.0);
    let r = Rect::new((cx - w / 2.0).clamp(4.0, WIDTH - w - 4.0), cy - 17.0, w, 34.0);

    s.push(Op::Shadow {
        rect: r,
        radius: 17.0,
        color: Rgba::BLACK.opacity(0.18),
        blur: 10.0,
        dy: 6.0,
    });
    s.fill(r, 17.0, p.surface.opacity(0.97));
    s.stroke(r.inset(0.25, 0.25), 17.0, p.hairline_strong, 0.75);
    // Body hit area first so buttons win on hit-testing while hovering anywhere pauses countdown.
    s.hit_area(r, Hit::ConfirmBody);

    // Countdown ring (22x22)
    let rx = r.x + 6.0 + 11.0;
    let ry = r.mid_y();
    let track = if c.hovering {
        p.hold.opacity(0.24)
    } else {
        p.ink.opacity(0.12)
    };
    s.circle(rx, ry, 10.0, None, Some((track, 2.2)));
    let frac = if c.total > 0.0 {
        (c.remaining / c.total).clamp(0.0, 1.0) as f32
    } else {
        0.0
    };
    s.arc(
        rx,
        ry,
        10.0,
        -std::f32::consts::FRAC_PI_2,
        std::f32::consts::TAU * frac,
        p.hold,
        2.2,
    );
    s.text(
        Rect::new(rx - 10.0, ry - 9.0, 20.0, 18.0),
        secs.to_string(),
        Font::MONO_STRONG,
        p.ink,
        Align::Center,
    );

    let mut x = r.x + 6.0 + 22.0 + 8.0;
    s.text(
        Rect::new(x, r.y, sum_w + 2.0, r.h),
        c.summary.clone(),
        Font::LABEL,
        p.ink,
        Align::Leading,
    );
    x += sum_w + 8.0;
    s.text(
        Rect::new(x, r.y, in_w, r.h),
        in_s,
        Font::CALLOUT,
        p.ink2,
        Align::Leading,
    );
    x += in_w + 8.0;
    s.push(Op::Line {
        from: (x, r.mid_y() - 9.0),
        to: (x, r.mid_y() + 9.0),
        color: p.hairline_strong,
        width: 0.75,
    });
    x += 8.0;

    let cancel_r = Rect::new(x, r.mid_y() - 11.0, cancel_w, 22.0);
    s.fill(
        cancel_r,
        11.0,
        p.ink
            .opacity(if hover == Some(Hit::ConfirmCancel) { 0.14 } else { 0.07 }),
    );
    s.text(cancel_r, "Cancel", Font::LABEL, p.ink, Align::Center);
    s.hit_area(cancel_r, Hit::ConfirmCancel);

    x = cancel_r.right() + 6.0;
    let now_r = Rect::new(x, r.mid_y() - 11.0, now_w, 22.0);
    if hover == Some(Hit::ConfirmApprove) {
        s.fill(now_r, 11.0, p.canopy_soft);
    }
    s.text(now_r, "Do it now", Font::LABEL, p.canopy, Align::Center);
    s.hit_area(now_r, Hit::ConfirmApprove);
}

#[allow(clippy::too_many_arguments)]
fn speech_bubble(s: &mut Scene, b: &Bubble, clock: f64, p: &Palette, ms: &dyn Measure, left: f32, cy: f32) {
    let alpha = b.opacity(clock);
    let visible = b.visible_chars(clock);
    let shown: String = b.text.chars().take(visible).collect();
    if shown.is_empty() && !b.transcript {
        return;
    }
    let max_w = (WIDTH - left - 12.0).min(216.0);
    let tw = (max_w - 24.0).max(40.0);
    let line_w = ms.width(&shown, Font::BUBBLE).ceil().min(tw) + 4.0;
    let th = ms
        .height(&shown, Font::BUBBLE, line_w.max(60.0))
        .ceil()
        .clamp(16.0, 62.0);
    let bw = (line_w + 24.0).min(max_w);
    let bh = th + 16.0;
    let dy = -4.0 * (1.0 - alpha);
    let r = Rect::new(left, (cy - bh / 2.0 + dy).max(4.0), bw, bh);

    s.push(Op::Shadow {
        rect: r,
        radius: radius::BUBBLE,
        color: Rgba::BLACK.opacity(0.14 * alpha),
        blur: 8.0,
        dy: 4.0,
    });
    s.fill(r, radius::BUBBLE, p.surface.opacity(0.95 * alpha));
    s.stroke(r.inset(0.25, 0.25), radius::BUBBLE, p.hairline.opacity(alpha), 0.75);
    let fg = if b.transcript {
        p.ink2.opacity(alpha)
    } else {
        p.ink.opacity(alpha)
    };
    s.wrapped(Rect::new(r.x + 12.0, r.y + 8.0, bw - 24.0, th), shown, Font::BUBBLE, fg);
    if b.transcript && (clock % 1.0) < 0.5 {
        let cx_cur = (r.x + 12.0 + line_w).min(r.right() - 8.0);
        let cy_cur = if th > 22.0 { r.bottom() - 8.0 - 14.0 } else { r.y + 8.0 };
        s.push(Op::RoundRect {
            rect: Rect::new(cx_cur, cy_cur, 1.5, 14.0),
            radius: 0.5,
            fill: Some(Paint::Solid(p.canopy.opacity(alpha))),
            stroke: None,
        });
    }
}

#[allow(clippy::too_many_arguments)]
fn pill(
    s: &mut Scene,
    state: BuddyState,
    text: &str,
    clock: f64,
    p: &Palette,
    ms: &dyn Measure,
    cx: f32,
    cy: f32,
    hover: bool,
) {
    let tw = ms.width(text, Font::LABEL).ceil().min(WIDTH - 60.0);
    let w = 10.0 + 6.0 + 7.0 + tw + 7.0 + 18.0 + 4.0;
    let r = Rect::new((cx - w / 2.0).max(1.0), cy - 13.0, w, 26.0);
    s.push(Op::Shadow {
        rect: r,
        radius: 13.0,
        color: Rgba::BLACK.opacity(0.16),
        blur: 9.0,
        dy: 6.0,
    });
    s.fill(r, 13.0, p.surface.opacity(0.96));
    s.stroke(r.inset(0.25, 0.25), 13.0, p.hairline, 0.5);
    let dot_a = if state == BuddyState::Listening {
        0.55 + 0.45 * (2.0 * std::f64::consts::PI * clock / 1.2).cos() as f32
    } else {
        1.0
    };
    s.circle(r.x + 13.0, r.mid_y(), 3.0, Some(p.dot(state).opacity(dot_a)), None);
    let label = Rect::new(r.x + 23.0, r.y, tw + 2.0, 26.0);
    s.text(label, text, Font::LABEL, p.ink, Align::Leading);
    let (sx, sy) = (r.right() - 4.0 - 9.0, r.mid_y());
    s.circle(sx, sy, 9.0, Some(p.ink.opacity(if hover { 0.18 } else { 0.10 })), None);
    s.glyph(Glyph::Square, sx, sy, 7.0, p.ink);
    s.hit_area(Rect::new(sx - 11.0, sy - 11.0, 22.0, 22.0), Hit::Stop);
}

#[cfg(test)]
mod tests {
    use super::super::draw::Estimate;
    use super::*;

    #[test]
    fn idle_shows_only_the_drop() {
        let s = layout(BuddyState::Idle, "", 0.0, 0.0, &Palette::light(), &Estimate, false);
        assert!(s.ops.iter().any(|o| matches!(o, Op::Drop { .. })));
        assert!(s.hits.is_empty());
        assert!(s.texts().is_empty());
    }

    #[test]
    fn a_working_drop_has_a_pill_with_stop() {
        let s = layout(
            BuddyState::Working,
            "Working",
            0.5,
            0.5,
            &Palette::dark(),
            &Estimate,
            false,
        );
        assert_eq!(s.texts(), vec!["Working"]);
        let stop = s.hits[0].0;
        assert!(stop.right() <= WIDTH && stop.bottom() <= HEIGHT);
        assert!(!follows(BuddyState::Working));
        assert!(follows(BuddyState::Thinking));
    }

    #[test]
    fn confirm_pill_replaces_label_pill_with_cancel_and_approve() {
        let c = ConfirmPending {
            id: "k1".into(),
            summary: "Press Return (send)".into(),
            total: 10.0,
            remaining: 7.4,
            hovering: false,
            shown_at: 0.0,
        };
        let s = layout_full(
            BuddyState::Waiting,
            "Waiting",
            Some(&c),
            None,
            0.0,
            None,
            0.5,
            0.5,
            &Palette::light(),
            &Estimate,
            None,
        );
        assert!(s.texts().contains(&"Cancel"));
        assert!(s.texts().contains(&"Do it now"));
        assert!(s.texts().contains(&"in 8 s"));
        assert!(s.hits.iter().any(|(_, h)| *h == Hit::ConfirmCancel));
        assert!(s.hits.iter().any(|(_, h)| *h == Hit::ConfirmApprove));
    }

    #[test]
    fn the_tip_rests_beside_the_pointer() {
        let (x, y) = origin_for_pointer(500.0, 300.0);
        assert_eq!((x + TIP.0, y + TIP.1), (524.0, 320.0));
    }

    #[test]
    fn confirm_pill_suppresses_overlapping_speech_bubble() {
        let c = ConfirmPending {
            id: "k2".into(),
            summary: "Delete file".into(),
            total: 5.0,
            remaining: 4.0,
            hovering: false,
            shown_at: 0.0,
        };
        let b = Bubble::say("Should stay hidden behind confirm".into(), 0.0);
        let s = layout_full(
            BuddyState::Waiting,
            "Waiting",
            Some(&c),
            Some(&b),
            0.0,
            None,
            0.5,
            1.0,
            &Palette::light(),
            &Estimate,
            None,
        );
        assert!(s.texts().contains(&"Delete file"));
        assert!(!s.texts().iter().any(|t| t.contains("Should stay hidden")));
    }

    #[test]
    fn click_ripple_draws_concentric_rings_at_drop_tip_within_bounds() {
        let base = layout_full(
            BuddyState::Working,
            "Working",
            None,
            None,
            0.0,
            None,
            0.2,
            0.2,
            &Palette::light(),
            &Estimate,
            None,
        );
        let rip = layout_full(
            BuddyState::Working,
            "Working",
            None,
            None,
            0.0,
            Some(0.15),
            0.2,
            0.2,
            &Palette::light(),
            &Estimate,
            None,
        );
        let ellipses = |sc: &Scene| {
            sc.ops
                .iter()
                .filter(|op| matches!(op, Op::Ellipse { cx, cy, .. } if (*cx - TIP.0).abs() < 0.1 && (*cy - TIP.1).abs() < 0.1))
                .count()
        };
        assert_eq!(ellipses(&base), 0);
        assert_eq!(ellipses(&rip), 2);
        // Expired ripple produces no rings.
        let expired = layout_full(
            BuddyState::Working,
            "Working",
            None,
            None,
            0.0,
            Some(CLICK_RIPPLE_S + 0.05),
            0.2,
            0.2,
            &Palette::light(),
            &Estimate,
            None,
        );
        assert_eq!(ellipses(&expired), 0);
    }

    #[test]
    fn drop_aura_tracks_drop_geometry_and_subpixel_offset() {
        let mut s = layout(
            BuddyState::Error,
            "Error",
            0.05,
            3.5,
            &Palette::light(),
            &Estimate,
            false,
        );
        let aura = s.ops.iter().find_map(|op| match *op {
            Op::DropAura {
                x, y, size, blur, dy, ..
            } => Some((x, y, size, blur, dy)),
            _ => None,
        });
        let drop = s.ops.iter().find_map(|op| match *op {
            Op::Drop { x, y, size, .. } => Some((x, y, size)),
            _ => None,
        });
        let (ax, ay, asz, blur, dy) = aura.expect("DropAura present");
        let (dx, dy0, dsz) = drop.expect("Drop present");
        assert_eq!((ax, ay, asz), (dx, dy0, dsz));
        // Glow stays comfortably inside the companion window top margin (no clipping).
        let k = asz / 28.0;
        let gy = ay + 16.0 * k + dy;
        let r = 9.0 * k + blur * 1.45;
        assert!(gy - r > 0.0, "aura clips top edge: gy={gy}, r={r}");

        offset_drop(&mut s, 0.25, -0.35);
        let shifted = s.ops.iter().find_map(|op| match *op {
            Op::Drop { x, y, .. } => Some((x, y)),
            _ => None,
        });
        assert_eq!(shifted, Some((dx + 0.25, dy0 - 0.35)));
    }
}
