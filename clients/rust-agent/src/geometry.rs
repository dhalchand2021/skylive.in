//! All rectangles are half-open, in global compositor logical pixels.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Rect {
    pub x: i32,
    pub y: i32,
    pub w: i32,
    pub h: i32,
}
impl Rect {
    pub fn intersection(self, other: Self) -> Option<Self> {
        let x = self.x.max(other.x);
        let y = self.y.max(other.y);
        let w = self
            .x
            .checked_add(self.w)?
            .min(other.x.checked_add(other.w)?)
            .checked_sub(x)?;
        let h = self
            .y
            .checked_add(self.h)?
            .min(other.y.checked_add(other.h)?)
            .checked_sub(y)?;
        (w > 0 && h > 0).then_some(Self { x, y, w, h })
    }

    pub fn point(self, x: i32, y: i32, width: usize, height: usize) -> Option<(i32, i32)> {
        fn axis(pos: i32, origin: i32, size: i32, n: usize) -> Option<i32> {
            if pos < 0 || pos as usize >= n || size <= 0 {
                return None;
            }
            let offset = (i64::from(pos) * i64::from(size) + n as i64 / 2) / n as i64;
            origin.checked_add((offset as i32).min(size - 1))
        }
        Some((axis(x, self.x, self.w, width)?, axis(y, self.y, self.h, height)?))
    }

    pub fn around(self, x: i32, y: i32, r: i32) -> Option<Self> {
        self.intersection(Self {
            x: x.checked_sub(r)?,
            y: y.checked_sub(r)?,
            w: 2 * r,
            h: 2 * r,
        })
    }

    pub fn spec(self) -> String {
        format!("{},{} {}x{}", self.x, self.y, self.w, self.h)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn corners_and_center_survive_fractional_scale_and_negative_origin() {
        let monitor = Rect {
            x: -1728,
            y: -400,
            w: 1728,
            h: 4096,
        };
        let app = Rect {
            x: -1800,
            y: -200,
            w: 1000,
            h: 1000,
        };
        let crop = monitor.intersection(app).unwrap();
        for r in [monitor, crop] {
            for u in [0, 1, 2] {
                for v in [0, 1, 2] {
                    let (x, y) = r.point(u * 500, v * 500, 1001, 1001).unwrap();
                    assert!((x - (r.x + (r.w * 500 * u + 500) / 1001)).abs() <= 1);
                    assert!((y - (r.y + (r.h * 500 * v + 500) / 1001)).abs() <= 1);
                }
            }
            assert_eq!(r.point(-1, 0, 1, 1), None);
            assert_eq!(r.point(1, 0, 1, 1), None);
            let roi = r.around(r.x, r.y, 12).unwrap();
            assert_eq!((roi.w, roi.h), (12, 12));
            assert_eq!(roi.point(11, 11, 12, 12), Some((r.x + 11, r.y + 11)));
            assert_eq!(roi.point(12, 11, 12, 12), None);
        }
    }
}
