//! Windows.Graphics.Capture. Full screen (the default): one capture item for
//! the chosen monitor, cropped to the plan's region (in points, mapped to
//! this monitor's pixels through its own DPI scale) with excluded apps'
//! windows blacked out. Private mode (opt-in): one item per top-level window
//! of the bound app instance, composited on black; no window means no frame,
//! and a failed window capture means no frame (never a fallback to the
//! monitor). D3D11 staging readback, change-gated frames (`gate::FrameGate`),
//! then JPEG through WIC.
//!
//! Monitors are re-read before every frame: a display added, removed or
//! resized (or a DPI change) closes every stream and starts them again, and
//! a chosen display that is gone yields no frame, never another display.
//!
//! Capture sessions stay open between frames, so Windows keeps its yellow
//! capture border around what is being shared for the whole run: the
//! system's own live indicator, next to the client's disclosure line.

use std::cell::RefCell;
use std::collections::HashMap;
use std::time::{Duration, Instant};

use freefall_client_core::backend::{Capture, Change, Frame};
use freefall_client_core::gate::{self, FrameGate};
use freefall_client_core::privacy::{CapturePlan, TargetBinding, WindowInfo};
use freefall_client_core::protocol::DisplayInfo;
use windows::Graphics::Capture::{Direct3D11CaptureFramePool, GraphicsCaptureItem, GraphicsCaptureSession};
use windows::Graphics::DirectX::Direct3D11::IDirect3DDevice;
use windows::Graphics::DirectX::DirectXPixelFormat;
use windows::Graphics::SizeInt32;
use windows::Win32::Foundation::{HMODULE, LPARAM, RECT};
use windows::Win32::Graphics::Direct3D::D3D_DRIVER_TYPE_HARDWARE;
use windows::Win32::Graphics::Direct3D11::{
    D3D11_CPU_ACCESS_READ, D3D11_CREATE_DEVICE_BGRA_SUPPORT, D3D11_MAP_READ, D3D11_MAPPED_SUBRESOURCE,
    D3D11_SDK_VERSION, D3D11_TEXTURE2D_DESC, D3D11_USAGE_STAGING, D3D11CreateDevice, ID3D11Device, ID3D11DeviceContext,
    ID3D11Multithread, ID3D11Texture2D,
};
use windows::Win32::Graphics::Dxgi::IDXGIDevice;
use windows::Win32::Graphics::Gdi::{EnumDisplayMonitors, GetMonitorInfoW, HDC, HMONITOR, MONITORINFO};
use windows::Win32::System::RemoteDesktop::ProcessIdToSessionId;
use windows::Win32::System::Threading::GetCurrentProcessId;
use windows::Win32::System::WinRT::Direct3D11::{CreateDirect3D11DeviceFromDXGIDevice, IDirect3DDxgiInterfaceAccess};
use windows::Win32::System::WinRT::Graphics::Capture::IGraphicsCaptureItemInterop;
use windows::Win32::UI::HiDpi::{GetDpiForMonitor, MDT_EFFECTIVE_DPI};
use windows::Win32::UI::WindowsAndMessaging::MONITORINFOF_PRIMARY;
use windows::core::{BOOL, Interface};

use super::jpeg::Jpeg;
use super::probe;
use crate::frame::{self, Bgra, Layer};
use crate::winlist;

const FORMAT: DirectXPixelFormat = DirectXPixelFormat::B8G8R8A8UIntNormalized;
const FIRST_FRAME_WAIT: Duration = Duration::from_secs(2);
/// Send at least one frame this often (s) when nothing changed.
const HEARTBEAT_S: f64 = 1.0;

fn err(what: &'static str) -> impl Fn(windows::core::Error) -> String {
    move |e| format!("capture: {what}: {e}")
}

struct D3d {
    device: ID3D11Device,
    context: ID3D11DeviceContext,
    winrt: IDirect3DDevice,
}

impl D3d {
    fn new() -> Result<D3d, String> {
        let mut device: Option<ID3D11Device> = None;
        let mut context: Option<ID3D11DeviceContext> = None;
        // SAFETY: out pointers are valid for the call.
        unsafe {
            D3D11CreateDevice(
                None,
                D3D_DRIVER_TYPE_HARDWARE,
                HMODULE::default(),
                D3D11_CREATE_DEVICE_BGRA_SUPPORT,
                None,
                D3D11_SDK_VERSION,
                Some(&mut device),
                None,
                Some(&mut context),
            )
        }
        .map_err(err("D3D11 device"))?;
        let device = device.ok_or("capture: no D3D11 device")?;
        let context = context.ok_or("capture: no D3D11 context")?;
        let guard: ID3D11Multithread = context.cast().map_err(err("D3D11 multithread"))?;
        // SAFETY: a valid context; the call only sets a flag.
        let _ = unsafe { guard.SetMultithreadProtected(true) };
        let dxgi: IDXGIDevice = device.cast().map_err(err("DXGI device"))?;
        // SAFETY: a valid DXGI device.
        let winrt: IDirect3DDevice = unsafe { CreateDirect3D11DeviceFromDXGIDevice(&dxgi) }
            .and_then(|i| i.cast())
            .map_err(err("WinRT device"))?;
        Ok(D3d { device, context, winrt })
    }

    fn read(&self, texture: &ID3D11Texture2D, size: SizeInt32) -> Result<Bgra, String> {
        let mut desc = D3D11_TEXTURE2D_DESC::default();
        // SAFETY: valid out pointer; the staging texture is created, copied,
        // mapped and unmapped on this thread, and read only while mapped.
        unsafe {
            texture.GetDesc(&mut desc);
            desc.Usage = D3D11_USAGE_STAGING;
            desc.BindFlags = 0;
            desc.CPUAccessFlags = D3D11_CPU_ACCESS_READ.0 as u32;
            desc.MiscFlags = 0;
            let mut staging: Option<ID3D11Texture2D> = None;
            self.device
                .CreateTexture2D(&desc, None, Some(&mut staging))
                .map_err(err("staging texture"))?;
            let staging = staging.ok_or("capture: no staging texture")?;
            self.context.CopyResource(&staging, texture);
            let mut mapped = D3D11_MAPPED_SUBRESOURCE::default();
            self.context
                .Map(&staging, 0, D3D11_MAP_READ, 0, Some(&mut mapped))
                .map_err(err("map"))?;
            let w = (size.Width.max(1) as u32).min(desc.Width);
            let h = (size.Height.max(1) as u32).min(desc.Height);
            let pitch = mapped.RowPitch as usize;
            let row = w as usize * 4;
            let img = if mapped.pData.is_null() || h == 0 || row == 0 || pitch < row {
                Err("capture: short texture readback".into())
            } else {
                let len = pitch * (h as usize - 1) + row;
                let bytes = std::slice::from_raw_parts(mapped.pData as *const u8, len);
                Bgra::from_rows(w, h, pitch, bytes)
            };
            self.context.Unmap(&staging, 0);
            img
        }
    }
}

/// One open capture: an item (monitor or window), its frame pool and session,
/// and the last frame (Windows only sends a frame when something changed).
struct Stream {
    pool: Direct3D11CaptureFramePool,
    session: GraphicsCaptureSession,
    size: SizeInt32,
    last: Option<Bgra>,
}

impl Stream {
    fn open(d3d: &D3d, item: GraphicsCaptureItem) -> Result<Stream, String> {
        let size = item.Size().map_err(err("item size"))?;
        let pool =
            Direct3D11CaptureFramePool::CreateFreeThreaded(&d3d.winrt, FORMAT, 2, size).map_err(err("frame pool"))?;
        let session = pool.CreateCaptureSession(&item).map_err(err("session"))?;
        session.StartCapture().map_err(err("start"))?;
        Ok(Stream {
            pool,
            session,
            size,
            last: None,
        })
    }

    /// The newest frame: drain what Windows queued, keep the last, read it
    /// back. Waits for the first frame; later, an unchanged screen reuses the
    /// previous one.
    fn latest(&mut self, d3d: &D3d) -> Result<&Bgra, String> {
        let deadline = Instant::now()
            + if self.last.is_none() {
                FIRST_FRAME_WAIT
            } else {
                Duration::ZERO
            };
        loop {
            let mut newest = None;
            while let Ok(f) = self.pool.TryGetNextFrame() {
                if let Some(old) = newest.replace(f) {
                    let _ = old.Close();
                }
            }
            if let Some(f) = newest {
                let content = f.ContentSize().map_err(err("content size"))?;
                if !frame::has_pixels(content.Width, content.Height) {
                    // A minimized or mid-resize window sends an empty frame:
                    // skip it (Recreate would fail with E_INVALIDARG) and keep
                    // the last frame, as for an unchanged screen.
                    let _ = f.Close();
                } else {
                    let surface = f.Surface().map_err(err("surface"))?;
                    let access: IDirect3DDxgiInterfaceAccess = surface.cast().map_err(err("surface access"))?;
                    // SAFETY: the surface wraps a D3D11 texture on our device.
                    let texture: ID3D11Texture2D = unsafe { access.GetInterface() }.map_err(err("texture"))?;
                    let img = d3d.read(&texture, content);
                    let _ = f.Close();
                    if content.Width != self.size.Width || content.Height != self.size.Height {
                        // The window or monitor changed size: new buffers for the next frames.
                        self.pool
                            .Recreate(&d3d.winrt, FORMAT, 2, content)
                            .map_err(err("recreate"))?;
                        self.size = content;
                    }
                    self.last = Some(img?);
                }
            }
            if self.last.is_some() || Instant::now() >= deadline {
                break;
            }
            std::thread::sleep(Duration::from_millis(10));
        }
        self.last
            .as_ref()
            .ok_or_else(|| "capture: Windows.Graphics.Capture sent no frame".into())
    }
}

impl Drop for Stream {
    fn drop(&mut self) {
        let _ = self.session.Close();
        let _ = self.pool.Close();
    }
}

#[derive(Clone, Copy, Debug, PartialEq)]
struct Monitor {
    handle: HMONITOR,
    /// `[left, top, right, bottom]`, physical pixels.
    rect: [i32; 4],
    /// Effective DPI scale of this monitor (1.0 = 96 dpi).
    scale: f64,
}

impl Monitor {
    fn origin_pt(&self) -> [f64; 2] {
        [self.rect[0] as f64 / self.scale, self.rect[1] as f64 / self.scale]
    }
    fn width_pt(&self) -> f64 {
        (self.rect[2] - self.rect[0]) as f64 / self.scale
    }
    fn height_pt(&self) -> f64 {
        (self.rect[3] - self.rect[1]) as f64 / self.scale
    }
}

unsafe extern "system" fn collect_monitor(m: HMONITOR, _: HDC, _: *mut RECT, lparam: LPARAM) -> BOOL {
    // SAFETY: lparam is the &mut Vec<(HMONITOR, bool, RECT)> passed below.
    let out = unsafe { &mut *(lparam.0 as *mut Vec<(HMONITOR, bool, RECT)>) };
    let mut info = MONITORINFO {
        cbSize: size_of::<MONITORINFO>() as u32,
        ..Default::default()
    };
    if unsafe { GetMonitorInfoW(m, &mut info) }.as_bool() {
        out.push((m, info.dwFlags & MONITORINFOF_PRIMARY != 0, info.rcMonitor));
    }
    BOOL(1)
}

/// Monitors, the primary first: display 1 is the primary monitor. Displays
/// left of or above the primary keep their negative origins (pixels).
fn monitors() -> Vec<Monitor> {
    let mut found: Vec<(HMONITOR, bool, RECT)> = Vec::new();
    // SAFETY: the callback only pushes into `found`, which outlives the call.
    let _ = unsafe { EnumDisplayMonitors(None, None, Some(collect_monitor), LPARAM(&mut found as *mut _ as isize)) };
    found.sort_by_key(|(_, primary, r)| (!primary, r.left, r.top));
    found
        .into_iter()
        .map(|(handle, _, r)| {
            let (mut dx, mut dy) = (96u32, 96u32);
            // SAFETY: a monitor handle from EnumDisplayMonitors; MDT_EFFECTIVE_DPI
            // gives the scale the desktop lays this monitor out at.
            let _ = unsafe { GetDpiForMonitor(handle, MDT_EFFECTIVE_DPI, &mut dx, &mut dy) };
            let scale = if (48..=960).contains(&dx) {
                dx as f64 / 96.0
            } else {
                1.0
            };
            Monitor {
                handle,
                rect: [r.left, r.top, r.right, r.bottom],
                scale,
            }
        })
        .collect()
}

/// The displays as the capture sees them (global points and scale): for the
/// tray picker. Reads the monitors only (no device or capture session).
pub fn display_list() -> Vec<DisplayInfo> {
    monitors()
        .iter()
        .enumerate()
        .map(|(i, m)| DisplayInfo {
            id: i as u32 + 1,
            width_pt: m.width_pt(),
            height_pt: m.height_pt(),
            scale: m.scale,
            origin: m.origin_pt(),
        })
        .collect()
}

pub struct WinCapture {
    d3d: D3d,
    jpeg: Jpeg,
    monitors: RefCell<Vec<Monitor>>,
    /// Open streams: monitors keyed by -(display id), windows by HWND.
    streams: RefCell<HashMap<isize, Stream>>,
    /// Private mode: the bound app instance. None: full screen only.
    target: Option<TargetBinding>,
    /// App names hidden from capture (`--exclude-app`, `exclude=`).
    exclude: Vec<String>,
    gate: RefCell<FrameGate>,
    clock: Instant,
}

impl WinCapture {
    pub fn new(target: Option<TargetBinding>, exclude: Vec<String>) -> Result<WinCapture, String> {
        let mut session = 0u32;
        // SAFETY: a plain out-parameter call on this process's own id.
        let session = unsafe { ProcessIdToSessionId(GetCurrentProcessId(), &mut session) }
            .ok()
            .map(|_| session);
        let supported =
            GraphicsCaptureSession::IsSupported().map_err(|e| format!("{} ({:#010x})", e.message(), e.code().0));
        if let Some(why) = frame::capture_unavailable(session, supported) {
            return Err(why);
        }
        let monitors = monitors();
        if monitors.is_empty() {
            return Err("capture: no monitor".into());
        }
        Ok(WinCapture {
            d3d: D3d::new()?,
            jpeg: Jpeg::new()?,
            monitors: RefCell::new(monitors),
            streams: RefCell::new(HashMap::new()),
            target,
            exclude,
            gate: RefCell::new(FrameGate::default()),
            clock: Instant::now(),
        })
    }

    /// Re-read the monitors; when one was added, removed, moved, resized or
    /// changed DPI, every stream is closed (frames stop for the old layout).
    fn refresh(&self) -> Vec<Monitor> {
        let now = monitors();
        let mut held = self.monitors.borrow_mut();
        if !now.is_empty()
            && (now.len() != held.len()
                || now
                    .iter()
                    .zip(held.iter())
                    .any(|(a, b)| a.rect != b.rect || (a.scale - b.scale).abs() > 1e-6))
        {
            self.streams.borrow_mut().clear();
            self.gate.borrow_mut().reset();
            *held = now.clone();
        }
        held.clone()
    }

    /// The monitor of the picked display; None when it is gone (nothing is
    /// captured then, never another display).
    fn picked(&self, display: u32) -> Option<Monitor> {
        let list = self.refresh();
        list.get(display.checked_sub(1)? as usize).copied()
    }

    /// A global rectangle in physical pixels, as global points of the monitor
    /// showing most of it (each display's origin is its pixels / its scale).
    fn to_points(&self, rect: [f64; 4], list: &[Monitor]) -> [f64; 4] {
        let mut best: Option<(&Monitor, f64)> = None;
        for m in list {
            let mr = [
                m.rect[0] as f64,
                m.rect[1] as f64,
                (m.rect[2] - m.rect[0]) as f64,
                (m.rect[3] - m.rect[1]) as f64,
            ];
            let x1 = rect[0].max(mr[0]);
            let y1 = rect[1].max(mr[1]);
            let x2 = (rect[0] + rect[2]).min(mr[0] + mr[2]);
            let y2 = (rect[1] + rect[3]).min(mr[1] + mr[3]);
            let area = (x2 - x1).max(0.0) * (y2 - y1).max(0.0);
            if area > best.map(|(_, a)| a).unwrap_or(0.0) {
                best = Some((m, area));
            }
        }
        let m = best.map(|(m, _)| *m).unwrap_or_else(|| list[0]);
        let o = m.origin_pt();
        [
            o[0] + (rect[0] - m.rect[0] as f64) / m.scale,
            o[1] + (rect[1] - m.rect[1] as f64) / m.scale,
            rect[2] / m.scale,
            rect[3] / m.scale,
        ]
    }

    fn interop() -> Result<IGraphicsCaptureItemInterop, String> {
        windows::core::factory::<GraphicsCaptureItem, IGraphicsCaptureItemInterop>().map_err(err("interop"))
    }

    fn monitor_stream(&self, display: u32, m: Monitor) -> Result<Bgra, String> {
        let key = -(display as isize);
        let mut streams = self.streams.borrow_mut();
        if let std::collections::hash_map::Entry::Vacant(slot) = streams.entry(key) {
            // SAFETY: a monitor handle from EnumDisplayMonitors, re-read above.
            let item: GraphicsCaptureItem =
                unsafe { Self::interop()?.CreateForMonitor(m.handle) }.map_err(err("monitor item"))?;
            slot.insert(Stream::open(&self.d3d, item)?);
        }
        streams.get_mut(&key).unwrap().latest(&self.d3d).cloned()
    }

    fn window_image(&self, hwnd: isize) -> Result<Bgra, String> {
        let mut streams = self.streams.borrow_mut();
        if let std::collections::hash_map::Entry::Vacant(slot) = streams.entry(hwnd) {
            // SAFETY: a top-level window handle of the bound target, checked by the caller.
            let item: GraphicsCaptureItem =
                unsafe { Self::interop()?.CreateForWindow(probe::hwnd(hwnd)) }.map_err(err("window item"))?;
            slot.insert(Stream::open(&self.d3d, item)?);
        }
        streams.get_mut(&hwnd).unwrap().latest(&self.d3d).cloned()
    }

    fn encode(&self, img: Bgra, owner: Option<TargetBinding>) -> Result<Frame, String> {
        let img = frame::fit(img, frame::MAX_EDGE);
        let g = gate::grid(
            &img.data,
            img.width as usize,
            img.height as usize,
            img.width as usize * 4,
        );
        let now = self.clock.elapsed().as_secs_f64();
        let Some(rect) = self
            .gate
            .borrow_mut()
            .feed_at(&g, img.width as i64, img.height as i64, now, HEARTBEAT_S)
        else {
            return Ok(Frame {
                jpeg: Vec::new(),
                width: img.width,
                height: img.height,
                owner,
                change: Change::Quiet,
            });
        };
        Ok(Frame {
            jpeg: self.jpeg.encode(&img)?,
            width: img.width,
            height: img.height,
            owner,
            change: Change::Send(rect),
        })
    }
}

fn intersect(a: [f64; 4], b: [f64; 4]) -> Option<[f64; 4]> {
    let x1 = a[0].max(b[0]);
    let y1 = a[1].max(b[1]);
    let x2 = (a[0] + a[2]).min(b[0] + b[2]);
    let y2 = (a[1] + a[3]).min(b[1] + b[3]);
    (x2 > x1 && y2 > y1).then_some([x1, y1, x2 - x1, y2 - y1])
}

impl Capture for WinCapture {
    fn refresh(&mut self) {
        let _ = WinCapture::refresh(self);
    }

    fn displays(&self) -> Vec<DisplayInfo> {
        self.refresh()
            .iter()
            .enumerate()
            .map(|(i, m)| DisplayInfo {
                id: i as u32 + 1,
                width_pt: m.width_pt(),
                height_pt: m.height_pt(),
                scale: m.scale,
                origin: m.origin_pt(),
            })
            .collect()
    }

    fn display_bounds(&self, display: u32) -> Option<[f64; 4]> {
        let m = self.picked(display)?;
        let o = m.origin_pt();
        Some([o[0], o[1], m.width_pt(), m.height_pt()])
    }

    fn windows(&self) -> Vec<WindowInfo> {
        let list = self.refresh();
        probe::windows()
            .into_iter()
            .map(|(_, w)| WindowInfo {
                owner: w.owner,
                rect: self.to_points(w.rect, &list),
                on_screen: w.on_screen,
            })
            .collect()
    }

    fn excluded(&self) -> Vec<TargetBinding> {
        if self.exclude.is_empty() {
            return Vec::new();
        }
        let windows = probe::windows();
        winlist::excluded_bindings(&windows, &self.exclude, &probe::image_path)
    }

    fn grab(&mut self, display: u32, plan: &CapturePlan) -> Result<Frame, String> {
        // The selected display is re-read: gone (unplugged), nothing at all.
        let m = self.picked(display).ok_or("capture: the selected display is gone")?;
        let s = m.scale;
        let Some(keep) = &plan.keep else {
            // Full screen: the monitor, cropped to the plan's region (points
            // to this monitor's pixels through its DPI scale).
            let img = self.monitor_stream(display, m)?;
            let origin = [m.rect[0] as f64, m.rect[1] as f64];
            let region_px = [
                plan.region[0] * s,
                plan.region[1] * s,
                plan.region[2] * s,
                plan.region[3] * s,
            ];
            let mut img = frame::crop(&img, origin, region_px)?;
            // Excluded apps: their rects (points to this monitor's pixels) are blacked out.
            let hides: Vec<[f64; 4]> = plan
                .hide
                .iter()
                .map(|r| [r[0] * s, r[1] * s, r[2] * s, r[3] * s])
                .collect();
            frame::blacken(&mut img, region_px, &hides);
            return self.encode(img, None);
        };
        // Private mode: only the bound instance's own windows, each from its
        // own capture item. Anything missing fails closed.
        let target = self.target.ok_or("capture: Private mode without a bound target")?;
        let windows = probe::windows();
        let order = winlist::paint_order(&windows, target);
        let mut wanted: Vec<(isize, [f64; 4], [f64; 4])> = Vec::new();
        for (hwnd, rect) in order {
            let (pid, _) = probe::owner_of(probe::hwnd(hwnd));
            if pid != target.pid || probe::start_time(pid) != Some(target.start_time) {
                return Err("capture: a window changed owner".into());
            }
            // The window's rect in points, checked against the kept rects (points).
            let pts = self.to_points(rect, &[m]);
            for k in keep {
                if let Some(part) = intersect(pts, *k) {
                    wanted.push((hwnd, pts, part));
                }
            }
        }
        if wanted.is_empty() {
            return Err("capture: no window of the target app on screen".into());
        }
        let live: Vec<isize> = wanted.iter().map(|(h, _, _)| *h).collect();
        self.streams.borrow_mut().retain(|k, _| *k < 0 || live.contains(k));
        let mut images: Vec<(Bgra, [f64; 4], [f64; 4])> = Vec::new();
        for (hwnd, pts, part) in wanted {
            let img = self.window_image(hwnd)?;
            // Checked again after the read: a Store frame can be handed to
            // another app between the check above and the capture. Its pixels
            // are dropped, never composited.
            let (pid, _) = probe::owner_of(probe::hwnd(hwnd));
            if pid != target.pid || probe::start_time(pid) != Some(target.start_time) {
                self.streams.borrow_mut().remove(&hwnd);
                continue;
            }
            images.push((img, pts, part));
        }
        if images.is_empty() {
            return Err("capture: no window of the target app on screen".into());
        }
        // Composite in physical pixels: the region (points) times the monitor's
        // scale; each window's layer starts where the window was on screen
        // (its rect in points times the scale) and keeps its own part.
        let region_px = [
            plan.region[0] * s,
            plan.region[1] * s,
            plan.region[2] * s,
            plan.region[3] * s,
        ];
        let layers: Vec<Layer> = images
            .iter()
            .map(|(image, pts, part)| Layer {
                image,
                origin: [pts[0] * s, pts[1] * s],
                keep: [part[0] * s, part[1] * s, part[2] * s, part[3] * s],
            })
            .collect();
        let img = frame::composite(region_px, &layers);
        self.encode(img, Some(target))
    }
}
