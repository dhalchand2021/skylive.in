//! The Windows overlay: one topmost, layered, click-through panel per
//! display (its physical rectangle at its own DPI scale), drawing what
//! [`freefall_client_core::draw`] places: shapes, ink, labels, note cards,
//! the written answer card (Copy, Insert, close), Guide's pointer and the
//! companion with its status animation. Nothing is posted to an app: a click
//! on a drawing becomes an [`OverlayEvent`] for the session, the panels are
//! transparent everywhere else, and they are excluded from capture unless
//! the drawing layer is visible to the model (full screen, drawings visible).
//! Password fields are never drawn over: the session refuses those drawings
//! before they reach the board.

use std::collections::HashMap;
use std::ffi::c_void;
use std::ptr;

use freefall_client_core::backend::{Companion, CompanionState, GuidePointer, Overlay, OverlayEvent, OverlayView};
use freefall_client_core::draw::{self, DrawBoard, DrawItem, DrawShape, Hit, Rect};
use freefall_client_core::protocol::DisplayInfo;
use windows::Win32::Foundation::{COLORREF, HINSTANCE, HWND, LPARAM, LRESULT, POINT, RECT, SIZE, WPARAM};
use windows::Win32::Graphics::Gdi::{
    AC_SRC_ALPHA, AC_SRC_OVER, ANTIALIASED_QUALITY, BI_RGB, BITMAPINFO, BITMAPINFOHEADER, BLENDFUNCTION,
    CLIP_DEFAULT_PRECIS, CreateCompatibleDC, CreateDIBSection, CreateFontW, DEFAULT_CHARSET, DIB_RGB_COLORS,
    DT_CALCRECT, DT_EDITCONTROL, DT_LEFT, DT_NOPREFIX, DT_SINGLELINE, DT_TOP, DT_WORDBREAK, DeleteDC, DeleteObject,
    DrawTextW, FF_DONTCARE, HBITMAP, HDC, HFONT, HGDIOBJ, OUT_DEFAULT_PRECIS, SelectObject, SetBkMode, SetTextColor,
    TRANSPARENT,
};
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::UI::Input::KeyboardAndMouse::{GetAsyncKeyState, VK_LBUTTON, VK_RBUTTON};
use windows::Win32::UI::WindowsAndMessaging::{
    CreateWindowExW, DefWindowProcW, DestroyWindow, GWL_EXSTYLE, GetCursorPos, GetWindowLongPtrW, RegisterClassExW,
    SW_HIDE, SW_SHOWNOACTIVATE, SetWindowDisplayAffinity, SetWindowLongPtrW, ShowWindow, ULW_ALPHA,
    UpdateLayeredWindow, WDA_EXCLUDEFROMCAPTURE, WDA_NONE, WINDOW_EX_STYLE, WNDCLASS_STYLES, WNDCLASSEXW,
    WS_EX_LAYERED, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_EX_TOPMOST, WS_EX_TRANSPARENT, WS_POPUP,
};
use windows::core::w;

use super::capture;

// ------------------------------------------------------------------ raster

/// Premultiplied BGRA pixels, the format UpdateLayeredWindow blends.
struct Canvas {
    w: i32,
    h: i32,
    px: Vec<u32>,
}

impl Canvas {
    fn new(w: i32, h: i32) -> Canvas {
        let w = w.max(1);
        let h = h.max(1);
        Canvas {
            w,
            h,
            px: vec![0; (w as usize) * (h as usize)],
        }
    }

    fn clear(&mut self) {
        self.px.fill(0);
    }

    fn blend(&mut self, x: i32, y: i32, c: [f32; 3], a: f32) {
        if x < 0 || y < 0 || x >= self.w || y >= self.h {
            return;
        }
        let a = a.clamp(0.0, 1.0);
        if a <= 0.0 {
            return;
        }
        let i = (y * self.w + x) as usize;
        let d = self.px[i];
        let da = ((d >> 24) & 0xFF) as f32;
        let dr = ((d >> 16) & 0xFF) as f32;
        let dg = ((d >> 8) & 0xFF) as f32;
        let db = (d & 0xFF) as f32;
        let r = c[0] * a + dr * (1.0 - a);
        let g = c[1] * a + dg * (1.0 - a);
        let b = c[2] * a + db * (1.0 - a);
        let oa = a * 255.0 + da * (1.0 - a);
        let byte = |v: f32| v.clamp(0.0, 255.0).round() as u32;
        self.px[i] = (byte(oa) << 24) | (byte(r) << 16) | (byte(g) << 8) | byte(b);
    }

    /// Fill pixels where `cov` returns 0...1 coverage.
    fn shade<F: Fn(f32, f32) -> f32>(&mut self, bbox: (i32, i32, i32, i32), c: [f32; 3], alpha: f32, cov: F) {
        if alpha <= 0.0 {
            return;
        }
        let x0 = bbox.0.max(0);
        let y0 = bbox.1.max(0);
        let x1 = bbox.2.min(self.w);
        let y1 = bbox.3.min(self.h);
        for y in y0..y1 {
            for x in x0..x1 {
                let k = cov(x as f32 + 0.5, y as f32 + 0.5);
                if k > 0.0 {
                    self.blend(x, y, c, alpha * k);
                }
            }
        }
    }
}

fn round_rect_sdf(x: f32, y: f32, cx: f32, cy: f32, hw: f32, hh: f32, r: f32) -> f32 {
    let qx = (x - cx).abs() - (hw - r);
    let qy = (y - cy).abs() - (hh - r);
    let outside = (qx.max(0.0) * qx.max(0.0) + qy.max(0.0) * qy.max(0.0)).sqrt();
    outside + qx.max(qy).min(0.0) - r
}

fn fill_round_rect(cv: &mut Canvas, r: (f32, f32, f32, f32), radius: f32, c: [f32; 3], alpha: f32) {
    let (x, y, w, h) = r;
    if w <= 0.0 || h <= 0.0 || alpha <= 0.0 {
        return;
    }
    let rad = radius.min(w / 2.0).min(h / 2.0).max(0.0);
    let (cx, cy, hw, hh) = (x + w / 2.0, y + h / 2.0, w / 2.0, h / 2.0);
    let bbox = (
        (x - 1.0).floor() as i32,
        (y - 1.0).floor() as i32,
        (x + w + 1.0).ceil() as i32,
        (y + h + 1.0).ceil() as i32,
    );
    cv.shade(bbox, c, alpha, |px, py| {
        (0.5 - round_rect_sdf(px, py, cx, cy, hw, hh, rad)).clamp(0.0, 1.0)
    });
}

fn stroke_round_rect(cv: &mut Canvas, r: (f32, f32, f32, f32), radius: f32, width: f32, c: [f32; 3], alpha: f32) {
    let (x, y, w, h) = r;
    if w <= 0.0 || h <= 0.0 || alpha <= 0.0 {
        return;
    }
    let rad = radius.min(w / 2.0).min(h / 2.0).max(0.0);
    let (cx, cy, hw, hh) = (x + w / 2.0, y + h / 2.0, w / 2.0, h / 2.0);
    let half = (width / 2.0).max(0.5);
    let bbox = (
        (x - half - 1.0).floor() as i32,
        (y - half - 1.0).floor() as i32,
        (x + w + half + 1.0).ceil() as i32,
        (y + h + half + 1.0).ceil() as i32,
    );
    cv.shade(bbox, c, alpha, |px, py| {
        (half + 0.5 - round_rect_sdf(px, py, cx, cy, hw, hh, rad).abs()).clamp(0.0, 1.0)
    });
}

fn fill_circle(cv: &mut Canvas, cx: f32, cy: f32, r: f32, c: [f32; 3], alpha: f32) {
    if r <= 0.0 || alpha <= 0.0 {
        return;
    }
    let bbox = (
        (cx - r - 1.0).floor() as i32,
        (cy - r - 1.0).floor() as i32,
        (cx + r + 1.0).ceil() as i32,
        (cy + r + 1.0).ceil() as i32,
    );
    cv.shade(bbox, c, alpha, |px, py| {
        let d = ((px - cx) * (px - cx) + (py - cy) * (py - cy)).sqrt();
        (r + 0.5 - d).clamp(0.0, 1.0)
    });
}

fn stroke_circle(cv: &mut Canvas, cx: f32, cy: f32, r: f32, width: f32, c: [f32; 3], alpha: f32) {
    if r <= 0.0 || alpha <= 0.0 {
        return;
    }
    let half = (width / 2.0).max(0.5);
    let bbox = (
        (cx - r - half - 1.0).floor() as i32,
        (cy - r - half - 1.0).floor() as i32,
        (cx + r + half + 1.0).ceil() as i32,
        (cy + r + half + 1.0).ceil() as i32,
    );
    cv.shade(bbox, c, alpha, |px, py| {
        let d = ((px - cx) * (px - cx) + (py - cy) * (py - cy)).sqrt();
        (half + 0.5 - (d - r).abs()).clamp(0.0, 1.0)
    });
}

fn ellipse_sdf(px: f32, py: f32, cx: f32, cy: f32, rx: f32, ry: f32) -> f32 {
    let dx = px - cx;
    let dy = py - cy;
    let f = (dx / rx) * (dx / rx) + (dy / ry) * (dy / ry);
    let gx = dx / (rx * rx);
    let gy = dy / (ry * ry);
    let g = (gx * gx + gy * gy).sqrt().max(1e-4);
    (f.sqrt() - 1.0) / g
}

#[allow(clippy::too_many_arguments)]
fn stroke_ellipse(cv: &mut Canvas, cx: f32, cy: f32, rx: f32, ry: f32, width: f32, c: [f32; 3], alpha: f32) {
    if rx <= 0.0 || ry <= 0.0 || alpha <= 0.0 {
        return;
    }
    let half = (width / 2.0).max(0.5);
    let bbox = (
        (cx - rx - half - 1.0).floor() as i32,
        (cy - ry - half - 1.0).floor() as i32,
        (cx + rx + half + 1.0).ceil() as i32,
        (cy + ry + half + 1.0).ceil() as i32,
    );
    cv.shade(bbox, c, alpha, |px, py| {
        (half + 0.5 - ellipse_sdf(px, py, cx, cy, rx, ry).abs()).clamp(0.0, 1.0)
    });
}

fn seg_dist(px: f32, py: f32, ax: f32, ay: f32, bx: f32, by: f32) -> f32 {
    let dx = bx - ax;
    let dy = by - ay;
    let len2 = dx * dx + dy * dy;
    let t = if len2 <= 1e-6 {
        0.0
    } else {
        (((px - ax) * dx + (py - ay) * dy) / len2).clamp(0.0, 1.0)
    };
    let qx = ax + dx * t;
    let qy = ay + dy * t;
    ((px - qx) * (px - qx) + (py - qy) * (py - qy)).sqrt()
}

fn stroke_segment(cv: &mut Canvas, a: (f32, f32), b: (f32, f32), width: f32, c: [f32; 3], alpha: f32) {
    if alpha <= 0.0 {
        return;
    }
    let r = (width / 2.0).max(0.35);
    let bbox = (
        (a.0.min(b.0) - r - 1.0).floor() as i32,
        (a.1.min(b.1) - r - 1.0).floor() as i32,
        (a.0.max(b.0) + r + 1.0).ceil() as i32,
        (a.1.max(b.1) + r + 1.0).ceil() as i32,
    );
    cv.shade(bbox, c, alpha, |px, py| {
        (r + 0.5 - seg_dist(px, py, a.0, a.1, b.0, b.1)).clamp(0.0, 1.0)
    });
}

/// Draw a polyline up to `progress` of its length (1 = the whole path).
fn stroke_polyline(cv: &mut Canvas, pts: &[(f32, f32)], width: f32, c: [f32; 3], alpha: f32, progress: f32) {
    if pts.len() < 2 || alpha <= 0.0 {
        return;
    }
    if progress >= 1.0 {
        for w in pts.windows(2) {
            stroke_segment(cv, w[0], w[1], width, c, alpha);
        }
        return;
    }
    let total: f32 = pts
        .windows(2)
        .map(|w| ((w[1].0 - w[0].0).powi(2) + (w[1].1 - w[0].1).powi(2)).sqrt())
        .sum();
    let mut left = total * progress.clamp(0.0, 1.0);
    if left <= 0.0 {
        return;
    }
    for w in pts.windows(2) {
        let d = ((w[1].0 - w[0].0).powi(2) + (w[1].1 - w[0].1).powi(2)).sqrt();
        if d <= 0.0 {
            continue;
        }
        if left >= d {
            stroke_segment(cv, w[0], w[1], width, c, alpha);
            left -= d;
        } else {
            let t = left / d;
            let mid = (w[0].0 + (w[1].0 - w[0].0) * t, w[0].1 + (w[1].1 - w[0].1) * t);
            stroke_segment(cv, w[0], mid, width, c, alpha);
            break;
        }
    }
}

fn smooth_local(pts: &[[f64; 2]], origin: [f64; 2], s: f64) -> Vec<(f32, f32)> {
    let local: Vec<[f64; 2]> = pts
        .iter()
        .map(|p| [(p[0] - origin[0]) * s, (p[1] - origin[1]) * s])
        .collect();
    if local.len() < 2 {
        return local.iter().map(|p| (p[0] as f32, p[1] as f32)).collect();
    }
    let segs = draw::smooth_segments(&local);
    let mut out = vec![(local[0][0] as f32, local[0][1] as f32)];
    for (i, seg) in segs.iter().enumerate() {
        let p1 = local[i];
        let p2 = seg.end;
        for k in 1..=8 {
            let t = k as f64 / 8.0;
            let u = 1.0 - t;
            let x = u * u * u * p1[0] + 3.0 * u * u * t * seg.c1[0] + 3.0 * u * t * t * seg.c2[0] + t * t * t * p2[0];
            let y = u * u * u * p1[1] + 3.0 * u * u * t * seg.c1[1] + 3.0 * u * t * t * seg.c2[1] + t * t * t * p2[1];
            out.push((x as f32, y as f32));
        }
    }
    out
}

// ------------------------------------------------------------------ text masks

const SCRATCH_W: i32 = 1600;
const SCRATCH_H: i32 = 1600;

type MaskKey = (String, i32, i32, i32, bool);

struct TextMask {
    w: i32,
    h: i32,
    cov: Vec<u8>,
}

/// GDI text drawn white on a black scratch DIB: the pixel's value is its
/// coverage, composited in the drawing colour (never a GDI palette colour).
struct Masker {
    dc: HDC,
    bitmap: HBITMAP,
    old: HGDIOBJ,
    bits: *mut u32,
    masks: Vec<TextMask>,
    index: HashMap<MaskKey, usize>,
}

impl Masker {
    fn new() -> Result<Masker, String> {
        // SAFETY: a memory DC and a top-down 32-bit DIB of our own.
        unsafe {
            let dc = CreateCompatibleDC(None);
            if dc.0.is_null() {
                return Err("overlay: CreateCompatibleDC failed".into());
            }
            let bmi = BITMAPINFO {
                bmiHeader: BITMAPINFOHEADER {
                    biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
                    biWidth: SCRATCH_W,
                    biHeight: -SCRATCH_H,
                    biPlanes: 1,
                    biBitCount: 32,
                    biCompression: BI_RGB.0,
                    ..Default::default()
                },
                ..Default::default()
            };
            let mut bits: *mut c_void = ptr::null_mut();
            let bitmap = match CreateDIBSection(Some(dc), &bmi, DIB_RGB_COLORS, &mut bits, None, 0) {
                Ok(b) => b,
                Err(e) => {
                    let _ = DeleteDC(dc);
                    return Err(format!("overlay: text bitmap: {e}"));
                }
            };
            let old = SelectObject(dc, HGDIOBJ(bitmap.0));
            Ok(Masker {
                dc,
                bitmap,
                old,
                bits: bits as *mut u32,
                masks: Vec::new(),
                index: HashMap::new(),
            })
        }
    }

    fn get(&mut self, text: &str, px: f32, weight: i32, max_w: f32, wrap: bool) -> Option<usize> {
        if text.is_empty() {
            return None;
        }
        let px_i = px.round().clamp(6.0, 200.0) as i32;
        let max_i = max_w.round().clamp(8.0, (SCRATCH_W - 4) as f32) as i32;
        let key = (text.to_string(), px_i, weight, max_i, wrap);
        if let Some(&i) = self.index.get(&key) {
            return Some(i);
        }
        if self.masks.len() > 256 {
            self.masks.clear();
            self.index.clear();
        }
        let mask = self.render(text, px_i, weight, max_i, wrap)?;
        let i = self.masks.len();
        self.masks.push(mask);
        self.index.insert(key, i);
        Some(i)
    }

    fn render(&mut self, text: &str, px: i32, weight: i32, max_w: i32, wrap: bool) -> Option<TextMask> {
        let height = -((px as f64 * 1.02).round() as i32).max(8);
        // SAFETY: GDI text into our own scratch DC; the font is deleted
        // and the previous font restored below.
        let font: HFONT = unsafe {
            CreateFontW(
                height,
                0,
                0,
                0,
                weight,
                0,
                0,
                0,
                DEFAULT_CHARSET,
                OUT_DEFAULT_PRECIS,
                CLIP_DEFAULT_PRECIS,
                ANTIALIASED_QUALITY,
                FF_DONTCARE.0 as u32,
                w!("Segoe UI"),
            )
        };
        if font.0.is_null() {
            return None;
        }
        unsafe {
            ptr::write_bytes(self.bits, 0, (SCRATCH_W * SCRATCH_H) as usize);
            let old_font = SelectObject(self.dc, HGDIOBJ(font.0));
            let _ = SetBkMode(self.dc, TRANSPARENT);
            let _ = SetTextColor(self.dc, COLORREF(0x00FF_FFFF));
            let mut wide: Vec<u16> = text.encode_utf16().collect();
            let flags = DT_LEFT
                | DT_TOP
                | DT_NOPREFIX
                | if wrap {
                    DT_WORDBREAK | DT_EDITCONTROL
                } else {
                    DT_SINGLELINE
                };
            let mut rect = RECT {
                left: 0,
                top: 0,
                right: max_w,
                bottom: SCRATCH_H,
            };
            let _ = DrawTextW(self.dc, &mut wide, &mut rect, flags | DT_CALCRECT);
            let w = (rect.right - rect.left).clamp(1, max_w);
            let h = (rect.bottom - rect.top).clamp(1, SCRATCH_H);
            let mut r = RECT {
                left: 0,
                top: 0,
                right: w,
                bottom: h,
            };
            let _ = DrawTextW(self.dc, &mut wide, &mut r, flags);
            SelectObject(self.dc, old_font);
            let _ = DeleteObject(HGDIOBJ(font.0));
            let mut cov = vec![0u8; (w * h) as usize];
            for y in 0..h {
                for x in 0..w {
                    let v = *self.bits.offset((y * SCRATCH_W + x) as isize);
                    cov[(y * w + x) as usize] = (v & 0xFF) as u8;
                }
            }
            Some(TextMask { w, h, cov })
        }
    }
}

impl Drop for Masker {
    fn drop(&mut self) {
        // SAFETY: objects this masker created on this thread.
        unsafe {
            let _ = SelectObject(self.dc, self.old);
            let _ = DeleteObject(HGDIOBJ(self.bitmap.0));
            let _ = DeleteDC(self.dc);
        }
    }
}

#[allow(clippy::too_many_arguments)]
fn paint_mask(
    cv: &mut Canvas,
    masker: &Masker,
    idx: usize,
    x: f32,
    y: f32,
    c: [f32; 3],
    alpha: f32,
    clip: (i32, i32, i32, i32),
) {
    let Some(m) = masker.masks.get(idx) else {
        return;
    };
    if alpha <= 0.0 {
        return;
    }
    let x0 = x.round() as i32;
    let y0 = y.round() as i32;
    for yy in 0..m.h {
        let py = y0 + yy;
        if py < clip.1 || py >= clip.3 {
            continue;
        }
        let row = yy * m.w;
        for xx in 0..m.w {
            let px = x0 + xx;
            if px < clip.0 || px >= clip.2 {
                continue;
            }
            let k = m.cov[(row + xx) as usize] as f32 / 255.0;
            if k > 0.0 {
                cv.blend(px, py, c, alpha * k);
            }
        }
    }
}

fn mask_size(masker: &Masker, idx: usize) -> (f32, f32) {
    masker
        .masks
        .get(idx)
        .map(|m| (m.w as f32, m.h as f32))
        .unwrap_or((0.0, 0.0))
}

// ------------------------------------------------------------------ panels

struct Panel {
    hwnd: HWND,
    display: DisplayInfo,
    phys: [i32; 4],
    mem_dc: HDC,
    bitmap: HBITMAP,
    old: HGDIOBJ,
    bits: *mut c_void,
    canvas: Canvas,
    transparent: bool,
    shown: bool,
    excluded: Option<bool>,
}

impl Panel {
    fn create(display: &DisplayInfo, hinstance: HINSTANCE) -> Result<Panel, String> {
        let phys = draw::physical_rect(display);
        let (x, y, w, h) = (phys[0], phys[1], phys[2].max(1), phys[3].max(1));
        let ex = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_TOPMOST | WS_EX_NOACTIVATE;
        // SAFETY: a borderless topmost layered window for this display only;
        // it never takes focus or appears in the taskbar.
        let hwnd = unsafe {
            CreateWindowExW(
                ex,
                w!("FreefallOverlay"),
                w!("Freefall"),
                WS_POPUP,
                x,
                y,
                w,
                h,
                None,
                None,
                Some(hinstance),
                None,
            )
        }
        .map_err(|e| format!("overlay: CreateWindowExW: {e}"))?;
        // SAFETY: a memory DC and a top-down 32-bit DIB the size of the panel.
        let (mem_dc, bitmap, old, bits) = unsafe {
            let dc = CreateCompatibleDC(None);
            if dc.0.is_null() {
                let _ = DestroyWindow(hwnd);
                return Err("overlay: CreateCompatibleDC failed".into());
            }
            let bmi = BITMAPINFO {
                bmiHeader: BITMAPINFOHEADER {
                    biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
                    biWidth: w,
                    biHeight: -h,
                    biPlanes: 1,
                    biBitCount: 32,
                    biCompression: BI_RGB.0,
                    ..Default::default()
                },
                ..Default::default()
            };
            let mut bits: *mut c_void = ptr::null_mut();
            let bitmap = match CreateDIBSection(Some(dc), &bmi, DIB_RGB_COLORS, &mut bits, None, 0) {
                Ok(b) => b,
                Err(e) => {
                    let _ = DeleteDC(dc);
                    let _ = DestroyWindow(hwnd);
                    return Err(format!("overlay: CreateDIBSection: {e}"));
                }
            };
            let old = SelectObject(dc, HGDIOBJ(bitmap.0));
            (dc, bitmap, old, bits)
        };
        // Excluded from capture unless the drawing layer is visible to the
        // model (applied on every show).
        let _ = unsafe { SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE) };
        Ok(Panel {
            hwnd,
            display: display.clone(),
            phys,
            mem_dc,
            bitmap,
            old,
            bits,
            canvas: Canvas::new(w, h),
            transparent: true,
            shown: false,
            excluded: Some(true),
        })
    }

    fn set_transparent(&mut self, transparent: bool) {
        if self.transparent == transparent {
            return;
        }
        // SAFETY: this panel's own window style; toggling WS_EX_TRANSPARENT
        // makes it click-through except while the pointer is on a drawing.
        unsafe {
            let cur = GetWindowLongPtrW(self.hwnd, GWL_EXSTYLE);
            let style = WINDOW_EX_STYLE(cur as u32);
            let next = if transparent {
                style | WS_EX_TRANSPARENT
            } else {
                style & !WS_EX_TRANSPARENT
            };
            SetWindowLongPtrW(self.hwnd, GWL_EXSTYLE, next.0 as isize);
        }
        self.transparent = transparent;
    }

    fn present(&mut self, visible_to_model: bool) -> Result<(), String> {
        // Copy the rendered pixels into the DIB the layered window reads.
        // SAFETY: both buffers are w*h premultiplied BGRA pixels.
        unsafe {
            ptr::copy_nonoverlapping(
                self.canvas.px.as_ptr() as *const u8,
                self.bits as *mut u8,
                self.canvas.px.len() * 4,
            );
        }
        let blend = BLENDFUNCTION {
            BlendOp: AC_SRC_OVER as u8,
            BlendFlags: 0,
            SourceConstantAlpha: 255,
            AlphaFormat: AC_SRC_ALPHA as u8,
        };
        let dst = POINT {
            x: self.phys[0],
            y: self.phys[1],
        };
        let size = SIZE {
            cx: self.canvas.w,
            cy: self.canvas.h,
        };
        let src = POINT { x: 0, y: 0 };
        // SAFETY: a layered window we created, its own memory DC of the
        // same size, and a premultiplied BGRA bitmap already written.
        unsafe {
            UpdateLayeredWindow(
                self.hwnd,
                None,
                Some(&dst),
                Some(&size),
                Some(self.mem_dc),
                Some(&src),
                COLORREF(0),
                Some(&blend),
                ULW_ALPHA,
            )
            .map_err(|e| format!("overlay: UpdateLayeredWindow: {e}"))?;
        }
        let excluded = !visible_to_model;
        if self.excluded != Some(excluded) {
            let want = if excluded { WDA_EXCLUDEFROMCAPTURE } else { WDA_NONE };
            // SAFETY: this panel's own window; capture visibility never
            // changes what the user sees.
            let _ = unsafe { SetWindowDisplayAffinity(self.hwnd, want) };
            self.excluded = Some(excluded);
        }
        if !self.shown {
            // SAFETY: showing without activating or moving focus.
            let _ = unsafe { ShowWindow(self.hwnd, SW_SHOWNOACTIVATE) };
            self.shown = true;
        }
        Ok(())
    }

    fn hide(&mut self) {
        if self.shown {
            // SAFETY: hiding this panel only.
            let _ = unsafe { ShowWindow(self.hwnd, SW_HIDE) };
            self.shown = false;
        }
    }
}

impl Drop for Panel {
    fn drop(&mut self) {
        // SAFETY: objects this panel created on this thread.
        unsafe {
            let _ = DestroyWindow(self.hwnd);
            let _ = SelectObject(self.mem_dc, self.old);
            let _ = DeleteObject(HGDIOBJ(self.bitmap.0));
            let _ = DeleteDC(self.mem_dc);
        }
    }
}

// ------------------------------------------------------------------ drawing

fn local_rect(r: &Rect, origin: [f64; 2], s: f64) -> (f32, f32, f32, f32) {
    (
        ((r.x - origin[0]) * s) as f32,
        ((r.y - origin[1]) * s) as f32,
        (r.w * s) as f32,
        (r.h * s) as f32,
    )
}

fn local_point(p: [f64; 2], origin: [f64; 2], s: f64) -> (f32, f32) {
    (((p[0] - origin[0]) * s) as f32, ((p[1] - origin[1]) * s) as f32)
}

fn rgb(c: draw::Color) -> ([f32; 3], f32) {
    ([c.r as f32 * 255.0, c.g as f32 * 255.0, c.b as f32 * 255.0], c.a as f32)
}

fn draw_button(cv: &mut Canvas, masker: &mut Masker, r: &Rect, label: &str, origin: [f64; 2], s: f64, opacity: f32) {
    let (x, y, w, h) = local_rect(r, origin, s);
    fill_round_rect(cv, (x, y, w, h), h / 2.0, [255.0, 255.0, 255.0], 0.12 * opacity);
    let px = 11.0 * s as f32;
    if let Some(i) = masker.get(label, px, 600, (w - 6.0 * s as f32).max(8.0), false) {
        let (mw, mh) = mask_size(masker, i);
        let clip = (0, 0, cv.w, cv.h);
        paint_mask(
            cv,
            masker,
            i,
            x + (w - mw) / 2.0,
            y + (h - mh) / 2.0,
            [245.0, 245.0, 248.0],
            0.96 * opacity,
            clip,
        );
    }
}

fn draw_close(cv: &mut Canvas, r: &Rect, origin: [f64; 2], s: f64, opacity: f32) {
    let (cx, cy) = local_point([r.mid_x(), r.mid_y()], origin, s);
    let rad = 9.0 * s as f32;
    fill_circle(cv, cx, cy, rad, [22.0, 22.0, 26.0], 0.88 * opacity);
    stroke_circle(cv, cx, cy, rad, 1.0 * s as f32, [255.0, 255.0, 255.0], 0.22 * opacity);
    let k = rad * 0.38;
    let w = 1.6 * s as f32;
    stroke_segment(
        cv,
        (cx - k, cy - k),
        (cx + k, cy + k),
        w,
        [245.0, 245.0, 248.0],
        0.95 * opacity,
    );
    stroke_segment(
        cv,
        (cx - k, cy + k),
        (cx + k, cy - k),
        w,
        [245.0, 245.0, 248.0],
        0.95 * opacity,
    );
}

#[allow(clippy::too_many_arguments)]
fn draw_label_pill(
    cv: &mut Canvas,
    masker: &mut Masker,
    text: &str,
    icon: Option<&str>,
    r: &Rect,
    origin: [f64; 2],
    s: f64,
    colour: [f32; 3],
    opacity: f32,
) {
    let (x, y, w, h) = local_rect(r, origin, s);
    if w <= 1.0 || h <= 1.0 {
        return;
    }
    let rad = 9.0 * s as f32;
    fill_round_rect(cv, (x, y, w, h), rad, [22.0, 22.0, 26.0], 0.88 * opacity);
    stroke_round_rect(
        cv,
        (x, y, w, h),
        rad,
        1.0 * s as f32,
        [255.0, 255.0, 255.0],
        0.16 * opacity,
    );
    let mark_x = x + (10.0 + draw::MARK / 2.0) as f32 * s as f32;
    fill_circle(
        cv,
        mark_x,
        y + h / 2.0,
        (draw::MARK / 2.0) as f32 * s as f32,
        colour,
        0.96 * opacity,
    );
    let tx = x + (10.0 + draw::MARK_SPAN) as f32 * s as f32 + if icon.is_some() { 18.0 * s as f32 } else { 0.0 };
    let max_w = (x + w - 8.0 * s as f32 - tx).max(8.0);
    let px = 12.5 * s as f32;
    if let Some(i) = masker.get(text, px, 600, max_w, false) {
        let (_, mh) = mask_size(masker, i);
        let clip = (x as i32, y as i32, (x + w) as i32, (y + h) as i32);
        paint_mask(
            cv,
            masker,
            i,
            tx,
            y + (h - mh) / 2.0,
            [245.0, 245.0, 248.0],
            0.97 * opacity,
            clip,
        );
    }
}

struct Row {
    text: String,
    px: f32,
    weight: i32,
    colour: [f32; 3],
    indent: f32,
    gap: f32,
    rule: bool,
}

fn answer_rows(text: &str, s: f64) -> Vec<Row> {
    let mut rows = Vec::new();
    let mut code = false;
    for raw in text.replace("\r\n", "\n").split('\n').collect::<Vec<_>>() {
        let line = raw.trim();
        if line.starts_with("```") {
            code = !code;
            continue;
        }
        if code {
            rows.push(Row {
                text: raw.to_string(),
                px: 11.5 * s as f32,
                weight: 400,
                colour: [255.0, 196.0, 158.0],
                indent: 10.0 * s as f32,
                gap: 3.0 * s as f32,
                rule: false,
            });
            continue;
        }
        if line.is_empty() {
            rows.push(Row {
                text: String::new(),
                px: 8.0 * s as f32,
                weight: 400,
                colour: [255.0; 3],
                indent: 0.0,
                gap: 4.0 * s as f32,
                rule: false,
            });
            continue;
        }
        if line == "---" || line == "***" {
            rows.push(Row {
                text: String::new(),
                px: 8.0 * s as f32,
                weight: 400,
                colour: [255.0; 3],
                indent: 0.0,
                gap: 8.0 * s as f32,
                rule: true,
            });
            continue;
        }
        let heading = line.chars().take_while(|c| *c == '#').count();
        let (body, px, weight) = if (1..=3).contains(&heading) && line[heading..].starts_with(' ') {
            let size = [16.5, 14.5, 13.0][heading - 1];
            (
                line[heading..].trim().to_string(),
                size * s as f32,
                if heading == 1 { 700 } else { 600 },
            )
        } else if let Some(rest) = line.strip_prefix("- ").or_else(|| line.strip_prefix("* ")) {
            (format!("• {}", plain_inline(rest)), 13.0 * s as f32, 400)
        } else if let Some(rest) = line.strip_prefix("• ") {
            (format!("• {}", plain_inline(rest)), 13.0 * s as f32, 400)
        } else {
            (plain_inline(line), 13.0 * s as f32, 400)
        };
        let indent = if body.starts_with('•') || body.chars().next().is_some_and(|c| c.is_ascii_digit()) {
            8.0 * s as f32
        } else {
            0.0
        };
        rows.push(Row {
            text: body,
            px,
            weight,
            colour: [245.0, 245.0, 248.0],
            indent,
            gap: 4.0 * s as f32,
            rule: false,
        });
    }
    rows
}

fn plain_inline(s: &str) -> String {
    s.replace("**", "").replace('`', "")
}

#[allow(clippy::too_many_arguments)]
fn draw_answer_rows(
    cv: &mut Canvas,
    masker: &mut Masker,
    text: &str,
    inner_x: f32,
    top: f32,
    inner_w: f32,
    bottom: f32,
    s: f64,
    opacity: f32,
) {
    let clip = (inner_x as i32, top as i32, (inner_x + inner_w) as i32, bottom as i32);
    let mut y = top;
    for row in answer_rows(text, s) {
        if y >= bottom {
            break;
        }
        if row.rule {
            let r = (inner_x, y + row.gap / 2.0, inner_w, (1.0 * s as f32).max(1.0));
            fill_round_rect(cv, r, 0.5, [255.0, 255.0, 255.0], 0.18 * opacity);
            y += row.gap + 2.0;
            continue;
        }
        if row.text.is_empty() {
            y += row.px + row.gap;
            continue;
        }
        let max_w = (inner_w - row.indent).max(8.0);
        let Some(i) = masker.get(&row.text, row.px, row.weight, max_w, true) else {
            continue;
        };
        let (_, mh) = mask_size(masker, i);
        if y + mh > bottom {
            // Clip the last block at the card's edge.
            paint_mask(cv, masker, i, inner_x + row.indent, y, row.colour, 0.96 * opacity, clip);
            break;
        }
        paint_mask(cv, masker, i, inner_x + row.indent, y, row.colour, 0.96 * opacity, clip);
        y += mh + row.gap;
    }
}

#[allow(clippy::too_many_arguments)]
fn draw_card_for(
    cv: &mut Canvas,
    masker: &mut Masker,
    item: &DrawItem,
    opacity: f32,
    origin: [f64; 2],
    s: f64,
    bounds: Rect,
    copied: Option<&(String, f64)>,
    now: f64,
) {
    let layout = draw::card_layout(item, bounds);
    let (x, y, w, h) = local_rect(&layout.rect, origin, s);
    let rad = 14.0 * s as f32;
    fill_round_rect(cv, (x, y, w, h), rad, [26.0, 26.0, 31.0], 0.94 * opacity);
    stroke_round_rect(
        cv,
        (x, y, w, h),
        rad,
        1.0 * s as f32,
        [255.0, 255.0, 255.0],
        0.18 * opacity,
    );
    // Header: the Freefall mark and name.
    let accent = [255.0, 98.0, 51.0];
    fill_circle(
        cv,
        x + 17.0 * s as f32,
        y + 18.0 * s as f32,
        4.5 * s as f32,
        accent,
        0.96 * opacity,
    );
    if let Some(i) = masker.get("Freefall", 10.5 * s as f32, 600, 120.0 * s as f32, false) {
        let (_, mh) = mask_size(masker, i);
        paint_mask(
            cv,
            masker,
            i,
            x + 26.0 * s as f32,
            y + 18.0 * s as f32 - mh / 2.0,
            [200.0, 200.0, 208.0],
            0.85 * opacity,
            (0, 0, cv.w, cv.h),
        );
    }
    draw_close(cv, &layout.close, origin, s, opacity);
    if item.is_answer() {
        let text = item.spec.text.as_deref().unwrap_or("");
        let copied_now = copied.is_some_and(|(id, until)| id == &item.id && *until > now);
        if let Some(r) = &layout.copy {
            draw_button(
                cv,
                masker,
                r,
                if copied_now { "Copied" } else { "Copy" },
                origin,
                s,
                opacity,
            );
        }
        if let Some(r) = &layout.insert {
            draw_button(cv, masker, r, "Insert", origin, s, opacity);
        }
        let inner_x = x + 14.0 * s as f32;
        let inner_w = w - 28.0 * s as f32;
        let top = y + 36.0 * s as f32;
        let bottom = y + h - 10.0 * s as f32;
        draw_answer_rows(cv, masker, text, inner_x, top, inner_w, bottom, s, opacity);
    } else {
        let text = item.spec.text.as_deref().unwrap_or("");
        let inner_x = x + 14.0 * s as f32;
        let inner_w = w - 28.0 * s as f32;
        let top = y + 34.0 * s as f32;
        let bottom = y + h - 10.0 * s as f32;
        if let Some(i) = masker.get(text, 12.5 * s as f32, 400, inner_w, true) {
            paint_mask(
                cv,
                masker,
                i,
                inner_x,
                top,
                [245.0, 245.0, 248.0],
                0.96 * opacity,
                (inner_x as i32, top as i32, (inner_x + inner_w) as i32, bottom as i32),
            );
        }
    }
}

#[allow(clippy::too_many_arguments)]
fn draw_item(
    cv: &mut Canvas,
    masker: &mut Masker,
    item: &DrawItem,
    now: f64,
    opacity: f32,
    origin: [f64; 2],
    s: f64,
    bounds: Rect,
    hover: Option<&str>,
    copied: Option<&(String, f64)>,
) {
    if item.is_card() {
        draw_card_for(cv, masker, item, opacity, origin, s, bounds, copied, now);
        return;
    }
    let shape = item.spec.shape;
    if shape == DrawShape::Erase {
        return;
    }
    let (c, ca) = rgb(item.spec.color());
    let progress = item.progress(now, false) as f32;
    // Shapes pop in with an ease-out; ink and strokes draw on at their pace.
    let pop = 0.35 + 0.65 * progress;
    let lw = (item.spec.line_width() * s) as f32;
    let colour_alpha = ca * opacity;
    match shape {
        DrawShape::Box | DrawShape::Highlight => {
            let (x, y, w, h) = local_rect(&item.place.rect, origin, s);
            let rad = 7.0 * s as f32;
            if shape == DrawShape::Highlight {
                fill_round_rect(cv, (x, y, w, h), rad, c, 0.30 * colour_alpha * pop);
            }
            stroke_round_rect(cv, (x, y, w, h), rad, lw, c, colour_alpha * pop);
        }
        DrawShape::Ellipse => {
            let (x, y, w, h) = local_rect(&item.place.rect, origin, s);
            stroke_ellipse(
                cv,
                x + w / 2.0,
                y + h / 2.0,
                w / 2.0,
                h / 2.0,
                lw,
                c,
                colour_alpha * pop,
            );
        }
        DrawShape::Circle => {
            let (cx, cy) = local_point([item.place.rect.mid_x(), item.place.rect.mid_y()], origin, s);
            let r = (item.place.rect.w / 2.0 * s) as f32;
            stroke_circle(cv, cx, cy, r, lw, c, colour_alpha * pop);
        }
        DrawShape::Line => {
            if item.place.points.len() >= 2 {
                let a = local_point(item.place.points[0], origin, s);
                let b = local_point(*item.place.points.last().unwrap(), origin, s);
                stroke_segment(cv, a, b, lw, c, colour_alpha * pop);
            }
        }
        DrawShape::Arrow => {
            if item.place.points.len() >= 2 {
                let a = item.place.points[0];
                let b = *item.place.points.last().unwrap();
                let control = draw::arrow_control(a, b, item.spec.straight);
                let mut pts = Vec::new();
                match control {
                    Some(ctrl) => {
                        for k in 0..=20 {
                            let t = k as f64 / 20.0;
                            let u = 1.0 - t;
                            let x = u * u * a[0] + 2.0 * u * t * ctrl[0] + t * t * b[0];
                            let y = u * u * a[1] + 2.0 * u * t * ctrl[1] + t * t * b[1];
                            pts.push(local_point([x, y], origin, s));
                        }
                    }
                    None => {
                        pts.push(local_point(a, origin, s));
                        pts.push(local_point(b, origin, s));
                    }
                }
                stroke_polyline(cv, &pts, lw, c, colour_alpha * pop, 1.0);
                let angle = draw::head_angle(a, b, control);
                let (h1, h2) = draw::head_corners(b, angle, 14.0);
                let tip = local_point(b, origin, s);
                stroke_segment(cv, tip, local_point(h1, origin, s), lw, c, colour_alpha * pop);
                stroke_segment(cv, tip, local_point(h2, origin, s), lw, c, colour_alpha * pop);
            }
        }
        DrawShape::Stroke | DrawShape::Pen | DrawShape::Marker => {
            if item.place.points.len() >= 2 {
                let pts = smooth_local(&item.place.points, origin, s);
                let ink_alpha = colour_alpha * if shape == DrawShape::Marker { 0.55 } else { 1.0 };
                let ink_progress = item.progress(now, false) as f32;
                stroke_polyline(cv, &pts, lw, c, ink_alpha, ink_progress);
            }
        }
        DrawShape::Step => {
            let (cx, cy) = local_point(item.place.anchor, origin, s);
            let r = (draw::BADGE / 2.0 * s) as f32;
            fill_circle(cv, cx, cy, r, c, colour_alpha * pop);
            stroke_circle(
                cv,
                cx,
                cy,
                r,
                1.5 * s as f32,
                [255.0, 255.0, 255.0],
                0.7 * opacity * pop,
            );
            let num = item.spec.step.unwrap_or(1).to_string();
            if let Some(i) = masker.get(&num, 13.0 * s as f32, 700, r * 1.8, false) {
                let (mw, mh) = mask_size(masker, i);
                paint_mask(
                    cv,
                    masker,
                    i,
                    cx - mw / 2.0,
                    cy - mh / 2.0,
                    [255.0, 255.0, 255.0],
                    0.98 * opacity * pop,
                    (0, 0, cv.w, cv.h),
                );
            }
            if let Some(text) = item.spec.text.as_deref().filter(|t| !t.is_empty()) {
                let at = draw::label_anchor(item, Some(bounds));
                let rect = draw::label_rect(text, item.spec.icon.as_deref(), at);
                draw_label_pill(
                    cv,
                    masker,
                    text,
                    item.spec.icon.as_deref(),
                    &rect,
                    origin,
                    s,
                    c,
                    opacity * pop,
                );
            }
        }
        DrawShape::Label => {
            if let Some(text) = item.spec.text.as_deref().filter(|t| !t.is_empty()) {
                let rect = draw::label_rect(text, item.spec.icon.as_deref(), item.place.anchor);
                draw_label_pill(
                    cv,
                    masker,
                    text,
                    item.spec.icon.as_deref(),
                    &rect,
                    origin,
                    s,
                    c,
                    opacity * pop,
                );
            }
        }
        DrawShape::Text => {
            if let Some(text) = item.spec.text.as_deref().filter(|t| !t.is_empty()) {
                let (ax, ay) = local_point(item.place.anchor, origin, s);
                let max_w = 500.0 * s as f32;
                if let Some(i) = masker.get(text, 15.0 * s as f32, 600, max_w, false) {
                    let (mw, mh) = mask_size(masker, i);
                    let mark = (draw::MARK_SPAN * s) as f32;
                    let pill = (
                        ax - 6.0 * s as f32,
                        ay - mh / 2.0 - 4.0 * s as f32,
                        mark + mw + 14.0 * s as f32,
                        mh + 8.0 * s as f32,
                    );
                    fill_round_rect(cv, pill, 8.0 * s as f32, [20.0, 20.0, 24.0], 0.70 * opacity * pop);
                    fill_circle(
                        cv,
                        ax + (draw::MARK / 2.0 * s) as f32,
                        ay,
                        (draw::MARK / 2.0 * s) as f32,
                        c,
                        0.96 * opacity * pop,
                    );
                    paint_mask(
                        cv,
                        masker,
                        i,
                        ax + mark,
                        ay - mh / 2.0,
                        [255.0, 255.0, 255.0],
                        0.98 * opacity * pop,
                        (0, 0, cv.w, cv.h),
                    );
                }
            }
        }
        DrawShape::Card | DrawShape::Answer | DrawShape::Erase => {}
    }
    // The close button appears on the drawing under the pointer.
    if hover == Some(item.id.as_str()) {
        draw_close(cv, &draw::close_rect(item), origin, s, opacity);
    }
}

fn state_colours(state: CompanionState) -> ([f32; 3], [f32; 3]) {
    let cases = |base: f32| ([base, base, base + 6.0], [base - 40.0, base - 40.0, base - 34.0]);
    match state {
        CompanionState::Working => ([255.0, 98.0, 51.0], [255.0, 120.0, 80.0]),
        CompanionState::Paused | CompanionState::Waiting | CompanionState::Confirm => {
            ([255.0, 184.0, 46.0], [255.0, 205.0, 90.0])
        }
        CompanionState::Listening => ([48.0, 176.0, 199.0], [90.0, 205.0, 225.0]),
        CompanionState::Error => ([255.0, 69.0, 58.0], [255.0, 110.0, 100.0]),
        CompanionState::Done => ([52.0, 199.0, 89.0], [90.0, 225.0, 120.0]),
        CompanionState::Idle => cases(150.0),
    }
}

fn state_animation(state: CompanionState, now: f64) -> f32 {
    let phase = (now * 2.4).fract() as f32;
    match state {
        CompanionState::Working => 0.85 + 0.30 * (now as f32 * 4.0).sin().abs(),
        CompanionState::Confirm => 0.85 + 0.35 * (1.0 - phase),
        CompanionState::Listening => 0.90 + 0.20 * (now as f32 * 6.0).sin().abs(),
        CompanionState::Waiting | CompanionState::Paused => 0.85 + 0.15 * phase,
        CompanionState::Error => 0.95,
        CompanionState::Done | CompanionState::Idle => 1.0,
    }
}

fn draw_companion(cv: &mut Canvas, masker: &mut Masker, c: &Companion, now: f64, s: f64) {
    let mut label = c.label.clone();
    if let Some(summary) = &c.confirm {
        let one: String = summary.split_whitespace().collect::<Vec<_>>().join(" ");
        let short: String = one.chars().take(50).collect();
        label = format!("{short} ({:.0} s)", c.remaining_s.ceil());
    }
    if label.is_empty() {
        label = match c.state {
            CompanionState::Working => "Working".into(),
            CompanionState::Paused => "Paused".into(),
            CompanionState::Listening => "Listening".into(),
            CompanionState::Waiting => "Waiting".into(),
            CompanionState::Error => "Something went wrong".into(),
            CompanionState::Confirm => "Confirm".into(),
            CompanionState::Done => "Done".into(),
            CompanionState::Idle => return,
        };
    }
    let px = 12.5 * s as f32;
    let Some(i) = masker.get(&label, px, 600, 420.0 * s as f32, false) else {
        return;
    };
    let (mw, mh) = mask_size(masker, i);
    let pad_l = 40.0 * s as f32;
    let pad_r = 16.0 * s as f32;
    let w = pad_l + mw + pad_r;
    let h = 34.0 * s as f32;
    let x = (cv.w as f32 - w) / 2.0;
    let y = 14.0 * s as f32;
    let rad = h / 2.0;
    fill_round_rect(cv, (x, y, w, h), rad, [22.0, 22.0, 26.0], 0.90);
    stroke_round_rect(cv, (x, y, w, h), rad, 1.0 * s as f32, [255.0, 255.0, 255.0], 0.16);
    let (dot, glow) = state_colours(c.state);
    let cx = x + 20.0 * s as f32;
    let cy = y + h / 2.0;
    let pulse = state_animation(c.state, now);
    fill_circle(cv, cx, cy, 9.0 * s as f32 * pulse, glow, 0.24);
    fill_circle(cv, cx, cy, 4.8 * s as f32, dot, 0.96);
    if c.state == CompanionState::Confirm {
        let ring = 9.0 * s as f32 + ((now * 2.0).fract() as f32) * 12.0 * s as f32;
        stroke_circle(
            cv,
            cx,
            cy,
            ring,
            1.5 * s as f32,
            glow,
            0.35 * (1.0 - (now * 2.0).fract() as f32),
        );
    }
    paint_mask(
        cv,
        masker,
        i,
        x + pad_l,
        y + (h - mh) / 2.0,
        [245.0, 245.0, 248.0],
        0.97,
        (0, 0, cv.w, cv.h),
    );
}

fn draw_pointer(cv: &mut Canvas, masker: &mut Masker, pt: &GuidePointer, now: f64, origin: [f64; 2], s: f64) {
    let (lx, ly) = local_point([pt.x, pt.y], origin, s);
    let fade = ((pt.until - now) / 0.5).clamp(0.0, 1.0) as f32;
    if fade <= 0.0 {
        return;
    }
    let pulse = 1.0 + 0.12 * (now as f32 * 5.0).sin();
    let r = 18.0 * s as f32 * pulse;
    let colour = [255.0, 98.0, 51.0];
    // An expanding ripple plus the steady ring and centre.
    let phase = (now * 1.6).fract() as f32;
    stroke_circle(
        cv,
        lx,
        ly,
        r + phase * 14.0 * s as f32,
        2.0 * s as f32,
        colour,
        0.45 * (1.0 - phase) * fade,
    );
    stroke_circle(cv, lx, ly, r, 3.0 * s as f32, colour, 0.95 * fade);
    fill_circle(cv, lx, ly, 5.0 * s as f32, colour, 0.95 * fade);
    if let Some(label) = pt.label.as_deref().filter(|l| !l.is_empty()) {
        let rect = draw::label_rect(label, None, [pt.x, pt.y + 26.0]);
        draw_label_pill(cv, masker, label, None, &rect, origin, s, colour, fade);
    }
}

fn companion_visible(c: &Companion) -> bool {
    c.state != CompanionState::Idle || !c.label.is_empty()
}

/// Render one panel: true when it shows something (otherwise it hides).
#[allow(clippy::too_many_arguments)]
fn render_panel(
    p: &mut Panel,
    view: &OverlayView,
    masker: &mut Masker,
    hover: Option<&str>,
    copied: Option<&(String, f64)>,
    cursor: Option<[f64; 2]>,
    displays: &[DisplayInfo],
) -> bool {
    let bounds = draw::display_bounds(&p.display);
    let origin = p.display.origin;
    let s = p.display.scale;
    p.canvas.clear();
    let mut any = false;
    for item in &view.items {
        let opacity = item.opacity(view.now) as f32;
        if opacity <= 0.0 || !draw::on_screen(item, &bounds) {
            continue;
        }
        draw_item(
            &mut p.canvas,
            masker,
            item,
            view.now,
            opacity,
            origin,
            s,
            bounds,
            hover,
            copied,
        );
        any = true;
    }
    if let Some(pt) = &view.pointer
        && pt.until > view.now
        && bounds.expand(40.0, 40.0).contains([pt.x, pt.y])
    {
        draw_pointer(&mut p.canvas, masker, pt, view.now, origin, s);
        any = true;
    }
    let companion_here = match cursor {
        Some(c) => bounds.contains(c),
        None => p.display.id == displays.first().map(|d| d.id).unwrap_or(1),
    };
    if companion_here && companion_visible(&view.companion) {
        draw_companion(&mut p.canvas, masker, &view.companion, view.now, s);
        any = true;
    }
    any
}

fn displays_match(a: &DisplayInfo, b: &DisplayInfo) -> bool {
    a.id == b.id && a.origin == b.origin && a.width_pt == b.width_pt && a.height_pt == b.height_pt && a.scale == b.scale
}

/// Overlay panels take no messages: they are click-through and read the
/// pointer from GetAsyncKeyState. DefWindowProcW handles everything.
unsafe extern "system" fn overlay_proc(hwnd: HWND, msg: u32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
    unsafe { DefWindowProcW(hwnd, msg, wparam, lparam) }
}

fn hinstance() -> Result<HINSTANCE, String> {
    // SAFETY: a plain module handle query.
    let module = unsafe { GetModuleHandleW(None) }.map_err(|e| format!("overlay: GetModuleHandleW: {e}"))?;
    Ok(HINSTANCE(module.0))
}

fn register_class(h: HINSTANCE) {
    let wc = WNDCLASSEXW {
        cbSize: std::mem::size_of::<WNDCLASSEXW>() as u32,
        style: WNDCLASS_STYLES(0),
        lpfnWndProc: Some(overlay_proc),
        cbClsExtra: 0,
        cbWndExtra: 0,
        hInstance: h,
        lpszClassName: w!("FreefallOverlay"),
        ..Default::default()
    };
    // SAFETY: registering our own window class; "already registered" is fine.
    let _ = unsafe { RegisterClassExW(&wc) };
}

// ------------------------------------------------------------------ the overlay backend

/// The overlay backend: created on the session thread; its panels live on
/// that thread only and are destroyed when the client ends.
#[derive(Default)]
pub struct WinOverlay {
    panels: Vec<Panel>,
    view: Option<OverlayView>,
    events: Vec<OverlayEvent>,
    left_down: bool,
    right_down: bool,
    hover: Option<String>,
    copied: Option<(String, f64)>,
    masker: Option<Masker>,
}

impl WinOverlay {
    fn ensure_panels(&mut self, displays: &[DisplayInfo]) -> Result<(), String> {
        let same = self.panels.len() == displays.len()
            && self
                .panels
                .iter()
                .zip(displays.iter())
                .all(|(p, d)| displays_match(&p.display, d));
        if same {
            return Ok(());
        }
        // Display configuration changed (added, removed, rescaled): old
        // panels go first, new ones take each display's physical rectangle.
        self.panels.clear();
        let h = hinstance()?;
        register_class(h);
        let mut panels = Vec::with_capacity(displays.len());
        for d in displays {
            let p = Panel::create(d, h)?;
            panels.push(p);
        }
        self.panels = panels;
        Ok(())
    }
}

impl Overlay for WinOverlay {
    fn show(&mut self, view: &OverlayView) -> Result<(), String> {
        self.view = Some(view.clone());
        let displays = capture::display_list();
        self.ensure_panels(&displays)?;
        if self.masker.is_none() {
            self.masker = Some(Masker::new()?);
        }
        // SAFETY: plain cursor query.
        let mut pt = POINT::default();
        let cursor_px = unsafe { GetCursorPos(&mut pt) }.ok().map(|_| (pt.x, pt.y));
        let cursor = cursor_px.and_then(|(x, y)| crate::pointer::pointer_points(x as f64, y as f64, &displays));
        let mut interactive: Option<u32> = None;
        let mut hit: Option<Hit> = None;
        if let Some(c) = cursor {
            if let Some(d) = displays.iter().find(|d| draw::display_bounds(d).contains(c)) {
                let mut board = DrawBoard::new();
                board.items = view.items.clone();
                hit = draw::hit_test(c, &board, view.now, draw::display_bounds(d));
                if hit.is_some() {
                    interactive = Some(d.id);
                }
            }
        }
        self.hover = hit.as_ref().map(|h| h.id().to_string());
        // Click edges: GetAsyncKeyState reads the buttons without a message
        // loop. Clicks land here only over an interactive drawing (the
        // panels are click-through everywhere else).
        // SAFETY: plain key-state queries.
        let left = unsafe { GetAsyncKeyState(VK_LBUTTON.0 as i32) } < 0;
        let right = unsafe { GetAsyncKeyState(VK_RBUTTON.0 as i32) } < 0;
        if left
            && !self.left_down
            && let Some(h) = &hit
        {
            match h {
                Hit::Copy(id) => {
                    self.copied = Some((id.clone(), view.now + 1.5));
                    self.events.push(OverlayEvent::Copy(id.clone()));
                }
                Hit::Insert(id) => self.events.push(OverlayEvent::Insert(id.clone())),
                Hit::Close(id) | Hit::Card(id) | Hit::Shape(id) => {
                    self.events.push(OverlayEvent::Close(id.clone()));
                }
            }
        }
        if right
            && !self.right_down
            && let Some(h) = &hit
        {
            self.events.push(OverlayEvent::Close(h.id().to_string()));
        }
        self.left_down = left;
        self.right_down = right;
        if let Some((_, until)) = &self.copied
            && *until <= view.now
        {
            self.copied = None;
        }
        for p in &mut self.panels {
            p.set_transparent(interactive != Some(p.display.id));
        }
        let hover = self.hover.clone();
        let copied = self.copied.clone();
        let masker = self.masker.as_mut().expect("masker created above");
        let mut first_err: Option<String> = None;
        for p in &mut self.panels {
            let any = render_panel(p, view, masker, hover.as_deref(), copied.as_ref(), cursor, &displays);
            if any {
                if let Err(e) = p.present(view.visible_to_model) {
                    first_err.get_or_insert(e);
                }
            } else {
                p.hide();
            }
        }
        match first_err {
            Some(e) => Err(e),
            None => Ok(()),
        }
    }

    fn poll(&mut self) -> Vec<OverlayEvent> {
        std::mem::take(&mut self.events)
    }
}
