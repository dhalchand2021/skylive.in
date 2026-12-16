//! Monitor capture and fail-closed Private capture for the shared session.
//!
//! Full-screen mode copies only the selected monitor. Private mode renders
//! only the bound process's visible windows with PrintWindow and composites
//! the allowed rectangles over black, so desktop pixels cannot enter a
//! private frame. GDI+ encodes the resulting pixels as the JPEG required by
//! the wire protocol.

use std::ffi::c_void;
use std::mem::size_of;

use freefall_client_core::backend::{Capture, Frame};
use freefall_client_core::privacy::{CapturePlan, TargetBinding, WindowInfo};
use freefall_client_core::protocol::DisplayInfo;

use crate::wnd;

type Hdc = *mut c_void;
type Hbitmap = *mut c_void;
type Hgdiobj = *mut c_void;
type Hmonitor = *mut c_void;
type Hwnd = *mut c_void;

const SRCCOPY: u32 = 0x00CC_0020;
const CAPTUREBLT: u32 = 0x4000_0000;
const DIB_RGB_COLORS: u32 = 0;
const BI_RGB: u32 = 0;
const PW_RENDERFULLCONTENT: u32 = 2;
const MAX_FRAME_PIXELS: u64 = 16_000_000;
const PIXEL_FORMAT_24BPP_RGB: i32 = 0x0002_1808;
const STREAM_SEEK_SET: u32 = 0;
const STREAM_SEEK_END: u32 = 2;

#[repr(C)]
#[derive(Clone, Copy, Default)]
struct Rect {
    left: i32,
    top: i32,
    right: i32,
    bottom: i32,
}

#[repr(C)]
struct MonitorInfoExW {
    size: u32,
    monitor: Rect,
    work: Rect,
    flags: u32,
    device: [u16; 32],
}

#[repr(C)]
#[derive(Clone, Copy, Default)]
struct BitmapInfoHeader {
    size: u32,
    width: i32,
    height: i32,
    planes: u16,
    bit_count: u16,
    compression: u32,
    image_size: u32,
    x_pixels_per_meter: i32,
    y_pixels_per_meter: i32,
    colors_used: u32,
    colors_important: u32,
}

#[repr(C)]
#[derive(Clone, Copy, Default)]
struct RgbQuad {
    blue: u8,
    green: u8,
    red: u8,
    reserved: u8,
}

#[repr(C)]
struct BitmapInfo {
    header: BitmapInfoHeader,
    colors: [RgbQuad; 1],
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct Bounds {
    left: i32,
    top: i32,
    right: i32,
    bottom: i32,
}

impl Bounds {
    fn from_xywh(rect: [f64; 4]) -> Option<Self> {
        if !rect.iter().all(|v| v.is_finite()) || rect[2] <= 0.0 || rect[3] <= 0.0 {
            return None;
        }
        let left = rect[0].floor();
        let top = rect[1].floor();
        let right = (rect[0] + rect[2]).ceil();
        let bottom = (rect[1] + rect[3]).ceil();
        if [left, top, right, bottom].iter().any(|v| *v < i32::MIN as f64 || *v > i32::MAX as f64) {
            return None;
        }
        let out = Self { left: left as i32, top: top as i32, right: right as i32, bottom: bottom as i32 };
        out.valid().then_some(out)
    }

    fn valid(self) -> bool {
        let width = i64::from(self.right) - i64::from(self.left);
        let height = i64::from(self.bottom) - i64::from(self.top);
        width > 0 && width <= i64::from(i32::MAX) && height > 0 && height <= i64::from(i32::MAX)
    }

    fn intersect(self, other: Self) -> Option<Self> {
        let out = Self {
            left: self.left.max(other.left),
            top: self.top.max(other.top),
            right: self.right.min(other.right),
            bottom: self.bottom.min(other.bottom),
        };
        (out.right > out.left && out.bottom > out.top).then_some(out)
    }

    fn width(self) -> i32 {
        self.right - self.left
    }

    fn height(self) -> i32 {
        self.bottom - self.top
    }

    fn xywh(self) -> [f64; 4] {
        [self.left as f64, self.top as f64, self.width() as f64, self.height() as f64]
    }
}

#[derive(Debug, Clone, Copy)]
struct Monitor {
    id: u32,
    bounds: Bounds,
    primary: bool,
    device: [u16; 32],
}

impl Monitor {
    fn info(self) -> DisplayInfo {
        DisplayInfo {
            id: self.id,
            width_pt: self.bounds.width() as f64,
            height_pt: self.bounds.height() as f64,
            scale: 1.0,
            origin: [self.bounds.left as f64, self.bounds.top as f64],
        }
    }
}

#[link(name = "user32")]
unsafe extern "system" {
    fn EnumDisplayMonitors(dc: Hdc, clip: *const Rect, callback: MonitorCallback, data: isize) -> i32;
    fn GetMonitorInfoW(monitor: Hmonitor, info: *mut MonitorInfoExW) -> i32;
    fn GetDC(hwnd: Hwnd) -> Hdc;
    fn ReleaseDC(hwnd: Hwnd, dc: Hdc) -> i32;
    fn PrintWindow(hwnd: Hwnd, dc: Hdc, flags: u32) -> i32;
    fn GetWindowThreadProcessId(hwnd: Hwnd, pid: *mut u32) -> u32;
    fn GetWindowRect(hwnd: Hwnd, rect: *mut Rect) -> i32;
}

#[link(name = "gdi32")]
unsafe extern "system" {
    fn CreateCompatibleDC(dc: Hdc) -> Hdc;
    fn DeleteDC(dc: Hdc) -> i32;
    fn CreateCompatibleBitmap(dc: Hdc, width: i32, height: i32) -> Hbitmap;
    fn DeleteObject(object: Hgdiobj) -> i32;
    fn SelectObject(dc: Hdc, object: Hgdiobj) -> Hgdiobj;
    fn BitBlt(dst: Hdc, x: i32, y: i32, width: i32, height: i32, src: Hdc, sx: i32, sy: i32, rop: u32) -> i32;
    fn GetDIBits(dc: Hdc, bitmap: Hbitmap, start: u32, lines: u32, bits: *mut c_void, info: *mut BitmapInfo, usage: u32) -> i32;
    fn PatBlt(dc: Hdc, x: i32, y: i32, width: i32, height: i32, rop: u32) -> i32;
}

type MonitorCallback = unsafe extern "system" fn(Hmonitor, Hdc, *mut Rect, isize) -> i32;

unsafe extern "system" fn collect_monitor(monitor: Hmonitor, _dc: Hdc, _rect: *mut Rect, data: isize) -> i32 {
    let out = unsafe { &mut *(data as *mut Vec<Monitor>) };
    let mut info = MonitorInfoExW {
        size: size_of::<MonitorInfoExW>() as u32,
        monitor: Rect::default(),
        work: Rect::default(),
        flags: 0,
        device: [0; 32],
    };
    if unsafe { GetMonitorInfoW(monitor, &mut info) } != 0 {
        let bounds = Bounds { left: info.monitor.left, top: info.monitor.top, right: info.monitor.right, bottom: info.monitor.bottom };
        if !bounds.valid() {
            return 1;
        }
        out.push(Monitor {
            id: 0,
            bounds,
            primary: info.flags & 1 != 0,
            device: info.device,
        });
    }
    1
}

fn monitors() -> Vec<Monitor> {
    wnd::dpi_aware();
    let mut found: Vec<Monitor> = Vec::new();
    let callback: MonitorCallback = collect_monitor;
    if unsafe { EnumDisplayMonitors(std::ptr::null_mut(), std::ptr::null(), callback, &mut found as *mut _ as isize) } == 0 {
        return Vec::new();
    }
    found.sort_by_key(|m| (!m.primary, m.bounds.left, m.bounds.top));
    for (index, monitor) in found.iter_mut().enumerate() {
        // Session ids start at 1 and keep the primary display as id 1.
        monitor.id = index as u32 + 1;
    }
    found
}

struct Bitmap {
    screen: Hdc,
    dc: Hdc,
    bitmap: Hbitmap,
    old: Hgdiobj,
    selected: bool,
    width: i32,
    height: i32,
}

impl Bitmap {
    fn new(width: i32, height: i32) -> Result<Self, String> {
        frame_layout(width as usize, height as usize)?;
        let screen = unsafe { GetDC(std::ptr::null_mut()) };
        if screen.is_null() {
            return Err("GetDC could not access the interactive desktop".into());
        }
        let dc = unsafe { CreateCompatibleDC(screen) };
        if dc.is_null() {
            unsafe { ReleaseDC(std::ptr::null_mut(), screen) };
            return Err("CreateCompatibleDC failed".into());
        }
        let bitmap = unsafe { CreateCompatibleBitmap(screen, width, height) };
        if bitmap.is_null() {
            unsafe {
                DeleteDC(dc);
                ReleaseDC(std::ptr::null_mut(), screen);
            }
            return Err("CreateCompatibleBitmap failed".into());
        }
        let old = unsafe { SelectObject(dc, bitmap) };
        if old.is_null() || old as isize == -1 {
            unsafe {
                DeleteObject(bitmap);
                DeleteDC(dc);
                ReleaseDC(std::ptr::null_mut(), screen);
            }
            return Err("SelectObject failed".into());
        }
        let bitmap = Self { screen, dc, bitmap, old, selected: true, width, height };
        // A successful PrintWindow call need not paint every pixel (for
        // example a shaped or partially painted window). Never expose old
        // driver memory from the newly allocated compatible bitmap.
        if unsafe { PatBlt(bitmap.dc, 0, 0, width, height, 0x0000_0042) } == 0 {
            return Err("could not clear the capture bitmap".into());
        }
        Ok(bitmap)
    }

    fn pixels(&mut self) -> Result<Vec<u8>, String> {
        if self.selected {
            let old = unsafe { SelectObject(self.dc, self.old) };
            if old.is_null() || old as isize == -1 {
                return Err("could not deselect the capture bitmap".into());
            }
            self.selected = false;
        }
        let (_, bytes) = frame_layout(self.width as usize, self.height as usize)?;
        let mut pixels = vec![0u8; bytes];
        let mut info = BitmapInfo {
            header: BitmapInfoHeader {
                size: size_of::<BitmapInfoHeader>() as u32,
                width: self.width,
                height: -self.height, // top-down rows
                planes: 1,
                bit_count: 24,
                compression: BI_RGB,
                image_size: 0,
                x_pixels_per_meter: 0,
                y_pixels_per_meter: 0,
                colors_used: 0,
                colors_important: 0,
            },
            colors: [RgbQuad::default()],
        };
        let rows = unsafe {
            GetDIBits(
                self.screen,
                self.bitmap,
                0,
                self.height as u32,
                pixels.as_mut_ptr().cast(),
                &mut info,
                DIB_RGB_COLORS,
            )
        };
        if rows != self.height {
            return Err("GetDIBits returned an incomplete frame".into());
        }
        Ok(pixels)
    }
}

impl Drop for Bitmap {
    fn drop(&mut self) {
        unsafe {
            if self.selected {
                SelectObject(self.dc, self.old);
            }
            DeleteDC(self.dc);
            DeleteObject(self.bitmap);
            ReleaseDC(std::ptr::null_mut(), self.screen);
        }
    }
}

fn stride(width: usize) -> usize {
    (width * 3 + 3) & !3
}

fn frame_layout(width: usize, height: usize) -> Result<(usize, usize), String> {
    let pixels = (width as u64).checked_mul(height as u64);
    if width == 0 || height == 0 || !matches!(pixels, Some(n) if n <= MAX_FRAME_PIXELS) {
        return Err("capture dimensions are outside the supported range".into());
    }
    let row = width
        .checked_mul(3)
        .and_then(|n| n.checked_add(3))
        .map(|n| n & !3)
        .ok_or("capture row size overflow")?;
    let bytes = row.checked_mul(height).ok_or("capture buffer size overflow")?;
    Ok((row, bytes))
}

fn window_is_bound(hwnd: Hwnd, binding: TargetBinding) -> bool {
    let mut pid = 0u32;
    if unsafe { GetWindowThreadProcessId(hwnd, &mut pid) } == 0 || pid != binding.pid {
        return false;
    }
    use freefall_client_core::privacy::ProcessProbe;
    crate::proc::WinProbe.start_time(pid) == Some(binding.start_time)
}

fn capture_display(bounds: Bounds) -> Result<(Vec<u8>, usize, usize), String> {
    let mut bitmap = Bitmap::new(bounds.width(), bounds.height())?;
    if unsafe {
        BitBlt(bitmap.dc, 0, 0, bounds.width(), bounds.height(), bitmap.screen, bounds.left, bounds.top, SRCCOPY | CAPTUREBLT)
    } == 0
    {
        return Err("BitBlt could not capture the selected display".into());
    }
    Ok((bitmap.pixels()?, stride(bounds.width() as usize), bounds.width() as usize))
}

fn capture_window(hwnd: isize, owner: TargetBinding) -> Result<(Vec<u8>, Bounds), String> {
    let hwnd = hwnd as Hwnd;
    if !window_is_bound(hwnd, owner) {
        return Err("target window ownership changed before PrintWindow".into());
    }
    let bounds = window_rect(hwnd)?;
    // PrintWindow starts at GetWindowRect's origin, which may include resize
    // borders omitted by the visible DWM bounds used for the private mask.
    let mut bitmap = Bitmap::new(bounds.width(), bounds.height())?;
    if unsafe { PrintWindow(hwnd, bitmap.dc, PW_RENDERFULLCONTENT) } == 0 {
        return Err("PrintWindow could not render a target window".into());
    }
    let pixels = bitmap.pixels()?;
    if !window_is_bound(hwnd, owner) || window_rect(hwnd)? != bounds {
        return Err("target window identity or bounds changed during PrintWindow".into());
    }
    Ok((pixels, bounds))
}

fn window_rect(hwnd: Hwnd) -> Result<Bounds, String> {
    let mut rect = Rect::default();
    if unsafe { GetWindowRect(hwnd, &mut rect) } == 0 {
        return Err("could not read the target window bounds".into());
    }
    let bounds = Bounds { left: rect.left, top: rect.top, right: rect.right, bottom: rect.bottom };
    if !bounds.valid() {
        return Err("invalid target window bounds".into());
    }
    Ok(bounds)
}

fn composite(
    canvas: &mut [u8],
    canvas_bounds: Bounds,
    source: &[u8],
    source_bounds: Bounds,
    allowed: Bounds,
) {
    let Some(rect) = source_bounds.intersect(allowed).and_then(|r| r.intersect(canvas_bounds)) else { return };
    let canvas_stride = stride(canvas_bounds.width() as usize);
    let source_stride = stride(source_bounds.width() as usize);
    let bytes = rect.width() as usize * 3;
    for y in rect.top..rect.bottom {
        let src = (y - source_bounds.top) as usize * source_stride + (rect.left - source_bounds.left) as usize * 3;
        let dst = (y - canvas_bounds.top) as usize * canvas_stride + (rect.left - canvas_bounds.left) as usize * 3;
        canvas[dst..dst + bytes].copy_from_slice(&source[src..src + bytes]);
    }
}

#[repr(C)]
#[derive(Clone, Copy)]
struct Guid {
    data1: u32,
    data2: u16,
    data3: u16,
    data4: [u8; 8],
}

const JPEG_ENCODER: Guid = Guid {
    data1: 0x557C_F401,
    data2: 0x1A04,
    data3: 0x11D3,
    data4: [0x9A, 0x73, 0x00, 0x00, 0xF8, 0x1E, 0xF3, 0x2E],
};

#[repr(C)]
struct GdiplusStartupInput {
    version: u32,
    debug_callback: *mut c_void,
    suppress_background_thread: i32,
    suppress_external_codecs: i32,
}

#[repr(C)]
struct IStream {
    vtable: *const *const c_void,
}

#[link(name = "gdiplus")]
unsafe extern "system" {
    fn GdiplusStartup(token: *mut usize, input: *const GdiplusStartupInput, output: *mut c_void) -> i32;
    fn GdiplusShutdown(token: usize);
    fn GdipCreateBitmapFromScan0(width: i32, height: i32, stride: i32, format: i32, scan0: *mut u8, image: *mut *mut c_void) -> i32;
    fn GdipDisposeImage(image: *mut c_void) -> i32;
    fn GdipSaveImageToStream(image: *mut c_void, stream: *mut IStream, encoder: *const Guid, params: *const c_void) -> i32;
}

#[link(name = "ole32")]
unsafe extern "system" {
    fn CreateStreamOnHGlobal(global: *mut c_void, delete_on_release: i32, stream: *mut *mut IStream) -> i32;
}

struct GdiPlus(usize);
impl Drop for GdiPlus {
    fn drop(&mut self) {
        unsafe { GdiplusShutdown(self.0) };
    }
}

struct GdiImage(*mut c_void);
impl Drop for GdiImage {
    fn drop(&mut self) {
        unsafe { GdipDisposeImage(self.0) };
    }
}

unsafe fn stream_method<T: Copy>(stream: *mut IStream, index: usize) -> T {
    let entry = unsafe { *(*stream).vtable.add(index) };
    assert_eq!(size_of::<T>(), size_of::<*const c_void>());
    unsafe { std::mem::transmute_copy::<*const c_void, T>(&entry) }
}

fn encode_jpeg(pixels: &[u8], width: usize, height: usize) -> Result<Vec<u8>, String> {
    let (stride_bytes, expected_bytes) = frame_layout(width, height)?;
    if pixels.len() != expected_bytes || stride_bytes > i32::MAX as usize {
        return Err("capture buffer does not match its dimensions".into());
    }
    let (mut token, input) = (
        0usize,
        GdiplusStartupInput { version: 1, debug_callback: std::ptr::null_mut(), suppress_background_thread: 0, suppress_external_codecs: 0 },
    );
    if unsafe { GdiplusStartup(&mut token, &input, std::ptr::null_mut()) } != 0 {
        return Err("GDI+ could not start the JPEG encoder".into());
    }
    let _gdiplus = GdiPlus(token);
    let mut image = std::ptr::null_mut();
    let status = unsafe {
        GdipCreateBitmapFromScan0(
            width as i32,
            height as i32,
            stride_bytes as i32,
            PIXEL_FORMAT_24BPP_RGB,
            pixels.as_ptr() as *mut u8,
            &mut image,
        )
    };
    if status != 0 || image.is_null() {
        return Err(format!("GDI+ could not create a JPEG bitmap (status {status})"));
    }
    let _image = GdiImage(image);
    let mut stream = std::ptr::null_mut();
    let hr = unsafe { CreateStreamOnHGlobal(std::ptr::null_mut(), 1, &mut stream) };
    if hr < 0 || stream.is_null() {
        return Err(format!("CreateStreamOnHGlobal failed (HRESULT 0x{:08X})", hr as u32));
    }
    let release: unsafe extern "system" fn(*mut IStream) -> u32 = unsafe { stream_method(stream, 2) };
    if unsafe { GdipSaveImageToStream(image, stream, &JPEG_ENCODER, std::ptr::null()) } != 0 {
        unsafe { release(stream) };
        return Err("GDI+ could not encode the capture as JPEG".into());
    }
    let seek: unsafe extern "system" fn(*mut IStream, i64, u32, *mut u64) -> i32 = unsafe { stream_method(stream, 5) };
    let read: unsafe extern "system" fn(*mut IStream, *mut c_void, u32, *mut u32) -> i32 = unsafe { stream_method(stream, 3) };
    let mut length = 0u64;
    if unsafe { seek(stream, 0, STREAM_SEEK_END, &mut length) } < 0 || length == 0 || length > 32 * 1024 * 1024 {
        unsafe { release(stream) };
        return Err("GDI+ produced an invalid JPEG size".into());
    }
    if unsafe { seek(stream, 0, STREAM_SEEK_SET, std::ptr::null_mut()) } < 0 {
        unsafe { release(stream) };
        return Err("GDI+ could not rewind the JPEG stream".into());
    }
    let mut output = vec![0u8; length as usize];
    let mut read_bytes = 0u32;
    let hr = unsafe { read(stream, output.as_mut_ptr().cast(), output.len() as u32, &mut read_bytes) };
    unsafe { release(stream) };
    if hr < 0 || read_bytes as usize != output.len() {
        return Err("GDI+ returned an incomplete JPEG".into());
    }
    Ok(output)
}

pub struct WindowsCapture {
    monitors: Vec<Monitor>,
}

impl WindowsCapture {
    pub fn new() -> Result<Self, String> {
        let monitors = monitors();
        if monitors.is_empty() {
            return Err("Windows reports no available display".into());
        }
        Ok(Self { monitors })
    }

    fn monitor(&self, display: u32) -> Option<Monitor> {
        self.monitors.iter().copied().find(|m| m.id == display)
    }
}

impl Capture for WindowsCapture {
    fn displays(&self) -> Vec<DisplayInfo> {
        self.monitors.iter().copied().map(Monitor::info).collect()
    }

    fn display_bounds(&self, display: u32) -> Option<[f64; 4]> {
        self.monitor(display).map(|m| m.bounds.xywh())
    }

    fn windows(&self) -> Vec<WindowInfo> {
        wnd::list().into_iter().map(|w| w.info).collect()
    }

    fn resolve_target(&self, query: &str) -> Option<(freefall_client_core::privacy::TargetBinding, String)> {
        let windows = wnd::list();
        wnd::resolve(&windows, query, &crate::proc::image_path)
    }

    fn grab(&mut self, display: u32, plan: &CapturePlan) -> Result<Frame, String> {
        let monitor = self.monitor(display).ok_or("unknown display")?;
        let current = monitors().into_iter().find(|m| m.id == display).ok_or("selected display is no longer available")?;
        if current.bounds != monitor.bounds || current.device != monitor.device {
            return Err("selected display changed; start a new session".into());
        }
        let region = Bounds::from_xywh(plan.region).ok_or("invalid capture region")?;
        let monitor_region = region.intersect(monitor.bounds).ok_or("capture region is outside the selected display")?;
        if monitor_region != region {
            return Err("capture region extends outside the selected display".into());
        }
        let width = region.width() as usize;
        let height = region.height() as usize;
        if (width as u64) * (height as u64) > MAX_FRAME_PIXELS {
            return Err("capture region exceeds the brain's 16 megapixel frame limit".into());
        }
        let raw = match (plan.owner, plan.keep.as_ref(), plan.windows) {
            (Some(owner), Some(keep), Some(window_count)) if !keep.is_empty() && window_count > 0 => {
                let (_, bytes) = frame_layout(width, height)?;
                let mut canvas = vec![0u8; bytes]; // private mode starts black
                let allowed: Vec<Bounds> = keep
                    .iter()
                    .map(|rect| Bounds::from_xywh(*rect).ok_or("invalid private capture mask"))
                    .collect::<Result<_, _>>()?;
                let mut captured = 0usize;
                // EnumWindows is front-to-back; compose in reverse so the front
                // target window is the last one painted where target windows overlap.
                let mut windows = wnd::list();
                windows.reverse();
                for window in windows.into_iter().filter(|w| w.info.owner == owner && w.info.on_screen) {
                    let window_bounds = Bounds::from_xywh(window.info.rect).ok_or("invalid target window bounds")?;
                    if !allowed.iter().any(|rect| window_bounds.intersect(*rect).and_then(|r| r.intersect(region)).is_some()) {
                        continue;
                    }
                    // Hosted Store apps must render their own CoreWindow;
                    // ApplicationFrameHost is a different process.
                    let (pixels, render_bounds) = capture_window(window.ax_root, owner)?;
                    for rect in &allowed {
                        let Some(clip) = window_bounds.intersect(*rect).and_then(|r| r.intersect(render_bounds)) else { continue };
                        composite(&mut canvas, region, &pixels, render_bounds, clip);
                        if clip.intersect(region).is_some() {
                            captured += 1;
                        }
                    }
                }
                if captured == 0 {
                    return Err("no target window could be rendered".into());
                }
                canvas
            }
            (None, None, None) => capture_display(region)?.0,
            _ => return Err("invalid capture plan".into()),
        };
        let jpeg = encode_jpeg(&raw, width, height)?;
        Ok(Frame {
            jpeg,
            width: width as u32,
            height: height as u32,
            owner: plan.owner,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn clips_composite_bounds_and_keeps_pixels_outside_the_allowed_rect_black() {
        let canvas_bounds = Bounds { left: 0, top: 0, right: 4, bottom: 2 };
        let source_bounds = Bounds { left: -1, top: 0, right: 3, bottom: 2 };
        let allowed = Bounds { left: 0, top: 0, right: 2, bottom: 2 };
        let source = vec![
            1, 1, 1, 2, 2, 2, 3, 3, 3, 0, 0, 0,
            4, 4, 4, 5, 5, 5, 6, 6, 6, 0, 0, 0,
        ];
        let mut canvas = vec![0; stride(4) * 2];
        composite(&mut canvas, canvas_bounds, &source, source_bounds, allowed);
        assert_eq!(&canvas[..12], &[2, 2, 2, 3, 3, 3, 0, 0, 0, 0, 0, 0]);
        assert_eq!(&canvas[stride(4)..stride(4) + 12], &[5, 5, 5, 6, 6, 6, 0, 0, 0, 0, 0, 0]);
    }

    #[test]
    fn rectangle_conversion_rejects_invalid_or_out_of_range_values() {
        assert_eq!(Bounds::from_xywh([1.0, 2.0, 3.0, 4.0]), Some(Bounds { left: 1, top: 2, right: 4, bottom: 6 }));
        assert!(Bounds::from_xywh([f64::NAN, 0.0, 2.0, 2.0]).is_none());
        assert!(Bounds::from_xywh([0.0, 0.0, 0.0, 2.0]).is_none());
        assert!(Bounds::from_xywh([i32::MIN as f64, 0.0, u32::MAX as f64, 1.0]).is_none());
    }

    #[test]
    fn frame_layout_checks_pixel_limits_and_row_padding() {
        assert_eq!(frame_layout(1, 1), Ok((4, 4)));
        assert_eq!(frame_layout(2, 2), Ok((8, 16)));
        assert!(frame_layout(0, 1).is_err());
        assert!(frame_layout(100_000_001, 1).is_err());
    }
}
