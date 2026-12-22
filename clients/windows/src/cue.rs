//! Target-cue geometry, DPI sizing and premultiplied BGRA sprite rendering.
//!
//! Pure math tested on any OS; `win::cue` only owns the layered Win32 window.

use freefall_client_core::cue::CueKind;

/// Logical marker diameter at 96 DPI (100% scaling), in pixels.
pub const BASE_DIAMETER: u32 = 44;
const MIN_DPI: u32 = 48;
const MAX_DPI: u32 = 576;
const MIN_DIAMETER: i32 = 24;
const MAX_DIAMETER: i32 = 256;
const MAX_COORD: f64 = 1_000_000.0;

/// Physical pixel rectangle of the square target-cue window.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CueRect {
    pub left: i32,
    pub top: i32,
    pub size: i32,
}

/// Square marker diameter in physical pixels for a monitor's effective DPI.
/// Zero falls back to standard 96 DPI.
pub fn size_for_dpi(dpi: u32) -> i32 {
    let dpi = if dpi == 0 { 96 } else { dpi.clamp(MIN_DPI, MAX_DPI) };
    let scaled = ((BASE_DIAMETER * dpi + 48) / 96) as i32;
    scaled.clamp(MIN_DIAMETER, MAX_DIAMETER)
}

/// Center the marker on `point` (physical pixels, may be negative on monitors
/// left of or above the primary display).
pub fn placement(point: [f64; 2], dpi: u32) -> Option<CueRect> {
    let [x, y] = point;
    if !x.is_finite() || !y.is_finite() || x.abs() > MAX_COORD || y.abs() > MAX_COORD {
        return None;
    }
    let size = size_for_dpi(dpi);
    let cx = x.round() as i32;
    let cy = y.round() as i32;
    Some(CueRect {
        left: cx - size / 2,
        top: cy - size / 2,
        size,
    })
}

/// Accent `(r, g, b)` for each cue phase.
pub fn accent_rgb(kind: CueKind) -> (u8, u8, u8) {
    match kind {
        CueKind::Preview => (37, 137, 255),
        CueKind::Acting => (16, 185, 129),
        CueKind::Confirm => (245, 158, 11),
    }
}

/// Render an anti-aliased ring + center dot into a top-down premultiplied
/// BGRA buffer (`size * size * 4` bytes) suitable for `UpdateLayeredWindow`.
pub fn render_bgra(size: i32, kind: CueKind) -> Vec<u8> {
    let n = size.max(1) as usize;
    let mut buf = vec![0u8; n * n * 4];
    let (ar, ag, ab) = accent_rgb(kind);
    let center = (n as f64 - 1.0) * 0.5;
    let max_r = n as f64 * 0.5;
    let ring_outer = max_r - 2.0;
    let ring_thickness = (n as f64 * 0.11).clamp(2.5, 8.0);
    let ring_inner = (ring_outer - ring_thickness).max(2.0);
    let halo_outer = (ring_outer + 1.5).min(max_r - 0.5);
    let dot_r = (n as f64 * 0.11).clamp(2.5, 7.0);

    for py in 0..n {
        let dy = py as f64 - center;
        for px in 0..n {
            let dx = px as f64 - center;
            let dist = (dx * dx + dy * dy).sqrt();

            // Smooth 1 px anti-aliased coverage for ring, center dot, and subtle dark halo.
            let ring_cov = ((ring_outer + 0.5 - dist).clamp(0.0, 1.0)) * ((dist - (ring_inner - 0.5)).clamp(0.0, 1.0));
            let dot_cov = (dot_r + 0.5 - dist).clamp(0.0, 1.0);
            let fg_alpha = (ring_cov.max(dot_cov) * 0.92).clamp(0.0, 1.0);

            let halo_cov = ((halo_outer + 0.5 - dist).clamp(0.0, 1.0)) * ((dist - (ring_inner - 2.0)).clamp(0.0, 1.0));
            let bg_alpha = (halo_cov * 0.45).clamp(0.0, 1.0);

            // Composite accent foreground over dark contrast halo (Porter-Duff src-over).
            let out_a = fg_alpha + bg_alpha * (1.0 - fg_alpha);
            if out_a <= 0.001 {
                continue;
            }
            let r = (ar as f64) * fg_alpha + 15.0 * bg_alpha * (1.0 - fg_alpha);
            let g = (ag as f64) * fg_alpha + 23.0 * bg_alpha * (1.0 - fg_alpha);
            let b = (ab as f64) * fg_alpha + 42.0 * bg_alpha * (1.0 - fg_alpha);
            let a_byte = (out_a * 255.0).round().clamp(0.0, 255.0) as u8;
            let idx = (py * n + px) * 4;
            buf[idx] = (b.round().clamp(0.0, a_byte as f64)) as u8;
            buf[idx + 1] = (g.round().clamp(0.0, a_byte as f64)) as u8;
            buf[idx + 2] = (r.round().clamp(0.0, a_byte as f64)) as u8;
            buf[idx + 3] = a_byte;
        }
    }
    buf
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dpi_scaling_covers_standard_and_mixed_scales() {
        assert_eq!(size_for_dpi(0), 44);
        assert_eq!(size_for_dpi(96), 44);
        assert_eq!(size_for_dpi(120), 55);
        assert_eq!(size_for_dpi(144), 66);
        assert_eq!(size_for_dpi(168), 77);
        assert_eq!(size_for_dpi(192), 88);
        assert!(size_for_dpi(1000) <= MAX_DIAMETER);
        assert!(size_for_dpi(1) >= MIN_DIAMETER);
    }

    #[test]
    fn placement_centers_on_positive_and_negative_coordinates() {
        assert_eq!(
            placement([500.0, 300.0], 96),
            Some(CueRect {
                left: 478,
                top: 278,
                size: 44,
            })
        );
        // Secondary monitor to the left of primary (negative x) at 150% DPI.
        assert_eq!(
            placement([-960.0, 540.0], 144),
            Some(CueRect {
                left: -993,
                top: 507,
                size: 66,
            })
        );
        assert_eq!(placement([f64::NAN, 10.0], 96), None);
        assert_eq!(placement([10.0, f64::INFINITY], 96), None);
        assert_eq!(placement([2_000_000.0, 10.0], 96), None);
    }

    #[test]
    fn rendered_sprite_is_premultiplied_transparent_at_corners_and_visible_at_center() {
        for kind in [CueKind::Preview, CueKind::Acting, CueKind::Confirm] {
            let size = size_for_dpi(96);
            let bgra = render_bgra(size, kind);
            assert_eq!(bgra.len(), (size as usize) * (size as usize) * 4);
            for px in bgra.chunks_exact(4) {
                let a = px[3];
                assert!(
                    px[0] <= a && px[1] <= a && px[2] <= a,
                    "premultiplied invariant: {px:?}"
                );
            }
            // Corner pixel is fully transparent.
            assert_eq!(bgra[3], 0);
            // Center dot pixel is opaque enough to see clearly.
            let c = (size as usize) / 2;
            let center_alpha = bgra[(c * size as usize + c) * 4 + 3];
            assert!(center_alpha > 200, "center dot visible: {center_alpha}");
        }
        assert_ne!(accent_rgb(CueKind::Preview), accent_rgb(CueKind::Acting));
        assert_ne!(accent_rgb(CueKind::Preview), accent_rgb(CueKind::Confirm));
    }
}
