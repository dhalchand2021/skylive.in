//! Pointer motion for Drive mode and the pointer lane: the agent's pointer
//! glides from where it is to each target at the "Pointer speed" setting
//! (slow, normal, fast: the macOS factors). The user's own mouse moves are
//! never paced: only the events the agent plans are expanded.
//!
//! Pure: the Win32 backend calls [`lane`] after checking the target window
//! and before posting the records (`win::input`). `pointer_points` maps a
//! physical pixel to global points for `client.state` and instant commands.

use freefall_client_core::plan::{PlannedEvent, PointerSpeed};
use freefall_client_core::protocol::DisplayInfo;

/// One glide step at Normal, in global points: 240 pt every 30 ms. Slow is
/// 0.65x (156 pt) and Fast 1.6x (384 pt), so the same glide takes longer
/// or shorter, not a single jump.
pub const STEP_PT: f64 = 240.0;
/// How long one glide step takes, in milliseconds.
pub const STEP_MS: u64 = 30;

/// Expand the agent's `MouseMove`s into a lane of steps from `from` (global
/// points, where the pointer is now). Every other event keeps its place;
/// the last move of each glide lands exactly on the planned point, and a
/// move within one step stays a single, immediate move.
pub fn lane(events: &[PlannedEvent], from: (f64, f64), speed: PointerSpeed) -> Vec<PlannedEvent> {
    let step = (STEP_PT * speed.factor()).max(1.0);
    let mut out = Vec::with_capacity(events.len());
    let mut at = from;
    for e in events {
        let PlannedEvent::MouseMove { x, y } = e else {
            out.push(e.clone());
            continue;
        };
        let (dx, dy) = (*x - at.0, *y - at.1);
        let dist = (dx * dx + dy * dy).sqrt();
        let steps = if dist.is_finite() && dist > step {
            (dist / step).ceil() as usize
        } else {
            1
        };
        for i in 1..steps {
            let t = i as f64 / steps as f64;
            out.push(PlannedEvent::MouseMove {
                x: at.0 + dx * t,
                y: at.1 + dy * t,
            });
            out.push(PlannedEvent::Sleep { ms: STEP_MS });
        }
        out.push(PlannedEvent::MouseMove { x: *x, y: *y });
        at = (*x, *y);
    }
    out
}

/// The display a physical pixel is on.
fn display_at(x_px: f64, y_px: f64, displays: &[DisplayInfo]) -> Option<&DisplayInfo> {
    displays.iter().find(|d| {
        let left = d.origin[0] * d.scale;
        let top = d.origin[1] * d.scale;
        x_px >= left && x_px < left + d.width_pt * d.scale && y_px >= top && y_px < top + d.height_pt * d.scale
    })
}

/// A physical pixel of the virtual desktop (`GetCursorPos`) to global
/// points, through the display that shows it (its own DPI scale): None when
/// no display holds the pixel.
pub fn pointer_points(x_px: f64, y_px: f64, displays: &[DisplayInfo]) -> Option<[f64; 2]> {
    let display = display_at(x_px, y_px, displays)?;
    Some([x_px / display.scale, y_px / display.scale])
}

/// A physical pixel rectangle (a UI Automation frame) to global points,
/// through the display holding its centre (mixed-DPI monitors keep each
/// their own scale).
pub fn pointer_rect(left: f64, top: f64, w: f64, h: f64, displays: &[DisplayInfo]) -> Option<[f64; 4]> {
    let display = display_at(left + w / 2.0, top + h / 2.0, displays)?;
    Some([
        left / display.scale,
        top / display.scale,
        w / display.scale,
        h / display.scale,
    ])
}

#[cfg(test)]
mod tests {
    use super::*;
    use freefall_client_core::lines::Button;

    #[test]
    fn a_far_move_glides_at_the_pointer_speed_and_short_ones_stay_immediate() {
        let at = (0.0, 0.0);
        let ev = [
            PlannedEvent::MouseMove { x: 500.0, y: 0.0 },
            PlannedEvent::MouseDown { button: Button::Left },
        ];
        for (speed, steps) in [
            (PointerSpeed::Slow, 4),
            (PointerSpeed::Normal, 3),
            (PointerSpeed::Fast, 2),
        ] {
            let out = lane(&ev, at, speed);
            let moves: Vec<f64> = out
                .iter()
                .filter_map(|e| match e {
                    PlannedEvent::MouseMove { x, .. } => Some(*x),
                    _ => None,
                })
                .collect();
            assert_eq!(moves.len(), steps, "{speed:?}");
            assert!((moves[0] - 500.0 / steps as f64).abs() < 1e-9, "even steps: {speed:?}");
            assert_eq!(*moves.last().unwrap(), 500.0, "lands on the target");
            let sleeps = out
                .iter()
                .filter(|e| **e == PlannedEvent::Sleep { ms: STEP_MS })
                .count();
            assert_eq!(sleeps, steps - 1, "a pause between steps: {speed:?}");
            assert_eq!(out.last().unwrap(), &PlannedEvent::MouseDown { button: Button::Left });
            // The lane follows the moves in order, each step after a pause.
            for i in 0..steps - 1 {
                assert!(matches!(out[2 * i + 1], PlannedEvent::Sleep { ms: STEP_MS }));
            }
        }
        // A move within one step is one move: the user never waits for it.
        assert_eq!(
            lane(&[PlannedEvent::MouseMove { x: 10.0, y: 0.0 }], at, PointerSpeed::Slow),
            [PlannedEvent::MouseMove { x: 10.0, y: 0.0 }]
        );
        // The lane starts from where the pointer is, and a second glide
        // continues from the first one's landing.
        let out = lane(
            &[
                PlannedEvent::MouseMove { x: 500.0, y: 0.0 },
                PlannedEvent::MouseMove { x: 1000.0, y: 0.0 },
            ],
            (500.0, 0.0),
            PointerSpeed::Fast,
        );
        let xs: Vec<f64> = out
            .iter()
            .filter_map(|e| match e {
                PlannedEvent::MouseMove { x, .. } => Some(*x),
                _ => None,
            })
            .collect();
        assert_eq!(xs, [500.0, 750.0, 1000.0], "continues from where the pointer is");
    }

    #[test]
    fn a_pixel_maps_to_global_points_through_its_display_scale() {
        let d = |id, origin, w, h, scale| DisplayInfo {
            id,
            origin,
            width_pt: w,
            height_pt: h,
            scale,
        };
        let displays = [
            d(1, [0.0, 0.0], 1280.0, 800.0, 1.0),
            d(2, [1280.0, 0.0], 1280.0, 800.0, 1.5),
        ];
        assert_eq!(pointer_points(100.0, 50.0, &displays), Some([100.0, 50.0]));
        // Display 2 starts at 1280 pt (1920 px at 150%): a pixel at 2880 px
        // is 1920 pt, which is inside display 2's 1280 pt width.
        assert_eq!(pointer_points(2880.0, 600.0, &displays), Some([1920.0, 400.0]));
        // 1920 px is the first pixel of display 2: 1280 pt.
        assert_eq!(pointer_points(1920.0, 0.0, &displays), Some([1280.0, 0.0]));
        assert_eq!(pointer_points(-1.0, 0.0, &displays), None);
        assert_eq!(pointer_points(0.0, 800.0, &displays), None);
        assert_eq!(pointer_points(3840.0, 0.0, &displays), None);
        // A password field's frame on display 2 maps through display 2's scale.
        assert_eq!(
            pointer_rect(1920.0, 0.0, 300.0, 60.0, &displays),
            Some([1280.0, 0.0, 200.0, 40.0])
        );
        assert_eq!(
            pointer_rect(100.0, 50.0, 30.0, 20.0, &displays),
            Some([100.0, 50.0, 30.0, 20.0])
        );
    }
}
