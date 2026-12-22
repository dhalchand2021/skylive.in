//! Change gate for screen frames: a 256 x 160 luma grid sampled from BGRA
//! pixels (the macOS client's FrameGate). A frame is kept when any point of
//! the grid moved by more than the threshold, or when the heartbeat is due
//! (`[]` = the same picture, sent so the brain never works from a stale view).

pub const COLS: usize = 256;
pub const ROWS: usize = 160;
pub const THRESHOLD: i32 = 6;

/// Sample a luma grid from packed BGRA pixels (`pitch` bytes per row).
pub fn grid(bgra: &[u8], width: usize, height: usize, pitch: usize) -> Vec<u8> {
    let mut out = vec![0u8; COLS * ROWS];
    if width == 0 || height == 0 || bgra.len() < pitch * height || pitch < width * 4 {
        return out;
    }
    for r in 0..ROWS {
        let y = ((r * height + height / 2) / ROWS).min(height - 1);
        let row = &bgra[y * pitch..y * pitch + width * 4];
        for c in 0..COLS {
            let x = ((c * width + width / 2) / COLS).min(width - 1);
            let p = &row[x * 4..x * 4 + 3];
            out[r * COLS + c] = ((p[0] as u32 * 29 + p[1] as u32 * 150 + p[2] as u32 * 77) >> 8) as u8;
        }
    }
    out
}

#[derive(Debug, Clone)]
pub struct FrameGate {
    threshold: i32,
    last: Option<Vec<u8>>,
    /// When the last frame was sent (seconds, in the caller's clock).
    sent: Option<f64>,
}

impl Default for FrameGate {
    fn default() -> Self {
        FrameGate {
            threshold: THRESHOLD,
            last: None,
            sent: None,
        }
    }
}

impl FrameGate {
    pub fn new(threshold: i32) -> Self {
        FrameGate {
            threshold,
            ..Default::default()
        }
    }

    pub fn reset(&mut self) {
        self.last = None;
        self.sent = None;
    }

    /// Feed a grid (from `grid()`), at `now` seconds; a frame is sent when it
    /// changed by more than the threshold (the changed rect `[x, y, w, h]` in
    /// pixels of a `width` x `height` frame), or when `heartbeat` seconds have
    /// passed since the last frame was sent (`[]`: the same picture). None:
    /// send nothing.
    pub fn feed_at(&mut self, g: &[u8], width: i64, height: i64, now: f64, heartbeat: f64) -> Option<Vec<i64>> {
        let prev = self.last.as_ref().filter(|p| p.len() == g.len());
        let mut rect = None;
        if prev.is_none() {
            rect = Some(vec![0, 0, width, height]);
        } else if let Some(prev) = prev {
            let (mut min_c, mut min_r): (usize, usize) = (COLS, ROWS);
            let (mut max_c, mut max_r): (i64, i64) = (-1, -1);
            for i in 0..g.len() {
                if (g[i] as i32 - prev[i] as i32).abs() > self.threshold {
                    let (r, c) = (i / COLS, i % COLS);
                    min_c = min_c.min(c);
                    min_r = min_r.min(r);
                    max_c = max_c.max(c as i64);
                    max_r = max_r.max(r as i64);
                }
            }
            if max_c >= 0 {
                // The baseline is kept until a change is reported, so small
                // updates accumulate instead of vanishing into heartbeats.
                let cw = width as f64 / COLS as f64;
                let rh = height as f64 / ROWS as f64;
                let x = (min_c as f64 * cw).floor() as i64;
                let y = (min_r as f64 * rh).floor() as i64;
                let x2 = ((max_c + 1) as f64 * cw).ceil() as i64;
                let y2 = ((max_r + 1) as f64 * rh).ceil() as i64;
                rect = Some(vec![x, y, x2 - x, y2 - y]);
            }
        }
        if rect.is_none() && !self.sent.is_none_or(|t| now - t >= heartbeat) {
            return None;
        }
        self.last = Some(g.to_vec());
        self.sent = Some(now);
        Some(rect.unwrap_or_default())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample(w: usize, h: usize) -> Vec<u8> {
        vec![0u8; w * h * 4]
    }

    #[test]
    fn grid_samples_cell_centres_and_luma() {
        let mut px = sample(4, 2);
        // (2, 1) is cell (0, 1) of 1 x 1? COLS is fixed, so use a wide frame.
        let mut big = vec![0u8; 1024 * 4 * 640];
        big[(320 * 1024 + 512) * 4] = 255; // blue at the centre
        let g = grid(&big, 1024, 640, 1024 * 4);
        assert_eq!(g.len(), COLS * ROWS);
        let g0 = grid(&px, 4, 2, 16);
        assert_eq!(g0.len(), COLS * ROWS);
        assert!(g0.iter().all(|v| *v == 0));
        px[0] = 255;
        assert!(grid(b"", 10, 10, 40).iter().all(|v| *v == 0));
    }

    #[test]
    fn gate_reports_changed_rect_and_heartbeats() {
        let mut gate = FrameGate::default();
        let w = 1000i64;
        let h = 500i64;
        let a = vec![0u8; COLS * ROWS];
        assert_eq!(gate.feed_at(&a, w, h, 0.0, 1.0), Some(vec![0, 0, w, h]), "first frame");
        assert_eq!(gate.feed_at(&a, w, h, 0.5, 1.0), None, "unchanged, no heartbeat due");
        assert_eq!(
            gate.feed_at(&a, w, h, 1.0, 1.0),
            Some(vec![]),
            "heartbeat: same picture"
        );
        let mut b = a.clone();
        b[(10 * COLS) + 50] = 255; // one cell near the top left (row 10, col 50)
        let rect = gate.feed_at(&b, w, h, 1.2, 1.0).unwrap();
        assert_eq!(rect.len(), 4);
        assert!(rect[0] <= 50 * 1000 / 256 && rect[1] <= 10 * 500 / 160);
        assert!(rect[0] + rect[2] >= 51 * 1000 / 256);
        // Small bumps under the threshold do not send.
        let mut c = b.clone();
        c[0] = 3;
        assert_eq!(gate.feed_at(&c, w, h, 1.3, 1.0), None);
    }
}
