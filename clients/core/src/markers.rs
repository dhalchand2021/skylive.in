//! Numbered Set-of-Mark markers on the copy of the screenshot sent to the
//! model: a red badge with the element's table number (`#N`) at the box's
//! top-left corner, clamped inside the image. Pure BGRA pixels, so the drawing
//! is testable on any OS; the Windows and macOS backends decode the JPEG,
//! call this and encode it again. The user's screen is never touched.

/// 5x7 digit glyphs, one bit per pixel, top row first.
const DIGITS: [[u8; 7]; 10] = [
    [0b01110, 0b10001, 0b10001, 0b10001, 0b10001, 0b10001, 0b01110],
    [0b00100, 0b01100, 0b00100, 0b00100, 0b00100, 0b00100, 0b01110],
    [0b01110, 0b10001, 0b00001, 0b00010, 0b00100, 0b01000, 0b11111],
    [0b11110, 0b00001, 0b00001, 0b01110, 0b00001, 0b00001, 0b11110],
    [0b00010, 0b00110, 0b01010, 0b10010, 0b11111, 0b00010, 0b00010],
    [0b11111, 0b10000, 0b11110, 0b00001, 0b00001, 0b10001, 0b01110],
    [0b00110, 0b01000, 0b10000, 0b11110, 0b10001, 0b10001, 0b01110],
    [0b11111, 0b00001, 0b00010, 0b00100, 0b01000, 0b01000, 0b01000],
    [0b01110, 0b10001, 0b10001, 0b01110, 0b10001, 0b10001, 0b01110],
    [0b01110, 0b10001, 0b10001, 0b01111, 0b00001, 0b00010, 0b01100],
];

/// The badge side in pixels for an image: larger screens get larger badges.
pub fn badge_size(width: u32, height: u32) -> i64 {
    let smallest = width.min(height) as f64;
    (smallest * 0.03).round().clamp(16.0, 36.0) as i64
}

/// Draws numbered badges into a 4-byte-per-pixel BGRA buffer. `marks` are
/// `(number, [x, y, w, h])` in the image's pixels. Numbers outside 1..=999
/// are skipped (tables number at most 150 elements). A badge is placed at the
/// box's top-left corner, shifted fully inside the image when near an edge.
pub fn draw_bgra(data: &mut [u8], width: u32, height: u32, stride: usize, marks: &[(u32, [i64; 4])]) {
    let (w, h) = (width as i64, height as i64);
    if w <= 0 || h <= 0 {
        return;
    }
    let side = badge_size(width, height);
    for &(n, [x, y, _, _]) in marks {
        if !(1..=999).contains(&n) {
            continue;
        }
        let left = x.clamp(0, (w - side).max(0));
        let top = y.clamp(0, (h - side).max(0));
        let digits: Vec<u8> = n.to_string().bytes().map(|b| b - b'0').collect();
        // 5x7 glyphs with one column between them and a one-pixel padding.
        let glyph_w = (5 * digits.len() as i64) + (digits.len() as i64 - 1);
        let scale = (((side - 4) / 7).min((side - 4) / glyph_w.max(1))).max(1);
        let text_w = glyph_w * scale;
        let text_h = 7 * scale;
        let tx = left + (side - text_w) / 2;
        let ty = top + (side - text_h) / 2;
        for by in 0..side {
            for bx in 0..side {
                let px = left + bx;
                let py = top + by;
                if px < 0 || py < 0 || px >= w || py >= h {
                    continue;
                }
                // Round badge with a one-pixel dark edge.
                let (dx, dy) = (bx as f64 + 0.5 - side as f64 / 2.0, by as f64 + 0.5 - side as f64 / 2.0);
                let d = (dx * dx + dy * dy).sqrt();
                let r = side as f64 / 2.0;
                if d > r {
                    continue;
                }
                let (b, g, red) = if d > r - 1.5 { (20, 20, 20) } else { (20, 20, 220) };
                put(data, stride, w, h, (px, py), [b, g, red]);
            }
        }
        for (i, digit) in digits.iter().enumerate() {
            let glyph = DIGITS[*digit as usize];
            let gx = tx + (i as i64) * (5 + 1) * scale;
            for (row, bits) in glyph.iter().enumerate() {
                for col in 0..5 {
                    if bits & (0b10000 >> col) == 0 {
                        continue;
                    }
                    for sy in 0..scale {
                        for sx in 0..scale {
                            let px = gx + (col as i64) * scale + sx;
                            let py = ty + (row as i64) * scale + sy;
                            put(data, stride, w, h, (px, py), [255, 255, 255]);
                        }
                    }
                }
            }
        }
    }
}

#[allow(clippy::too_many_arguments)]
fn put(data: &mut [u8], stride: usize, w: i64, h: i64, (x, y): (i64, i64), [b, g, r]: [u8; 3]) {
    if x < 0 || y < 0 || x >= w || y >= h {
        return;
    }
    let i = y as usize * stride + x as usize * 4;
    if i + 4 > data.len() {
        return;
    }
    data[i] = b;
    data[i + 1] = g;
    data[i + 2] = r;
    data[i + 3] = 255;
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn badges_mark_the_box_corner_and_clamp_near_edges() {
        let (w, h) = (200u32, 120u32);
        let stride = w as usize * 4;
        let mut img = vec![0u8; stride * h as usize];
        // One mark at an ordinary box, one number past 99, one box past the edge.
        draw_bgra(
            &mut img,
            w,
            h,
            stride,
            &[(12, [50, 40, 80, 20]), (123, [w as i64 - 4, h as i64 - 4, 10, 10])],
        );
        let at = |x: usize, y: usize| {
            let i = y * stride + x * 4;
            [img[i], img[i + 1], img[i + 2], img[i + 3]]
        };
        let side = badge_size(w, h);
        assert!(side >= 16);
        let corner = at(50 + side as usize / 2, 40 + side as usize / 2);
        assert!(corner[2] > 150 && corner[3] == 255, "red badge drawn: {corner:?}");
        // An untouched pixel stays transparent black.
        assert_eq!(at(5, 100), [0, 0, 0, 0]);
        // Clamped badge is fully inside the image: its centre carries the badge.
        let far = at(w as usize - side as usize / 2, h as usize - side as usize / 2);
        assert!(far[3] == 255, "clamped badge sits at the corner: {far:?}");
        // No marks, no change.
        let mut plain = vec![7u8; stride * h as usize];
        let before = plain.clone();
        draw_bgra(&mut plain, w, h, stride, &[]);
        assert_eq!(plain, before);
    }
}
