//! Layered, click-through, no-activate, topmost Win32 target-cue window,
//! excluded from capture with `WDA_EXCLUDEFROMCAPTURE`.
//!
//! Fails closed: if `SetWindowDisplayAffinity(..., WDA_EXCLUDEFROMCAPTURE)`
//! fails, the window is destroyed immediately and `start()` returns `Err`, so
//! the cue can never appear in a captured frame sent to a model.

use std::ffi::c_void;
use std::sync::mpsc::channel;
use std::sync::{Arc, Condvar, Mutex};
use std::thread::JoinHandle;
use std::time::{Duration, Instant};

use freefall_client_core::cue::{CueSink, CueState};
use windows::Win32::Foundation::{COLORREF, HWND, LPARAM, LRESULT, POINT, SIZE, WPARAM};
use windows::Win32::Graphics::Gdi::{
    AC_SRC_ALPHA, AC_SRC_OVER, BI_RGB, BITMAPINFO, BITMAPINFOHEADER, BLENDFUNCTION, CreateCompatibleDC,
    CreateDIBSection, DIB_RGB_COLORS, DeleteDC, DeleteObject, HGDIOBJ, MONITOR_DEFAULTTONEAREST, MonitorFromPoint,
    SelectObject,
};
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::UI::HiDpi::{GetDpiForMonitor, MDT_EFFECTIVE_DPI};
use windows::Win32::UI::WindowsAndMessaging::{
    CreateWindowExW, DefWindowProcW, DestroyWindow, DispatchMessageW, GetMessageW, GetWindowDisplayAffinity,
    HTTRANSPARENT, HWND_TOPMOST, IsWindowVisible, MSG, PostMessageW, PostQuitMessage, RegisterClassW, SW_HIDE,
    SWP_NOACTIVATE, SWP_SHOWWINDOW, SetWindowDisplayAffinity, SetWindowPos, ShowWindow, TranslateMessage, ULW_ALPHA,
    UpdateLayeredWindow, WDA_EXCLUDEFROMCAPTURE, WM_APP, WM_CLOSE, WM_DESTROY, WM_NCHITTEST, WNDCLASSW, WS_EX_LAYERED,
    WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_EX_TOPMOST, WS_EX_TRANSPARENT, WS_POPUP,
};
use windows::core::w;

use crate::cue;
use crate::hooks::{self, Pumped};

const WM_APP_UPDATE: u32 = WM_APP + 1;

struct Shared {
    desired: Mutex<(u64, CueState)>,
    applied: (Mutex<u64>, Condvar),
}

impl Shared {
    fn new() -> Self {
        Shared {
            desired: Mutex::new((0, CueState::Hidden)),
            applied: (Mutex::new(0), Condvar::new()),
        }
    }
}

extern "system" fn wndproc(hwnd: HWND, msg: u32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
    match msg {
        // Click-through even if a hit test reaches the layered window.
        WM_NCHITTEST => LRESULT(HTTRANSPARENT as isize),
        WM_CLOSE => {
            // SAFETY: our own window handle on its owning thread.
            let _ = unsafe { DestroyWindow(hwnd) };
            LRESULT(0)
        }
        WM_DESTROY => {
            // SAFETY: terminates this UI thread's message loop.
            unsafe { PostQuitMessage(0) };
            LRESULT(0)
        }
        // SAFETY: default processing for all other Win32 messages.
        _ => unsafe { DefWindowProcW(hwnd, msg, wparam, lparam) },
    }
}

fn dpi_at(point: [f64; 2]) -> u32 {
    let pt = POINT {
        x: point[0].round() as i32,
        y: point[1].round() as i32,
    };
    // SAFETY: MonitorFromPoint and GetDpiForMonitor read monitor metrics only.
    unsafe {
        let mon = MonitorFromPoint(pt, MONITOR_DEFAULTTONEAREST);
        let (mut dx, mut dy) = (0u32, 0u32);
        if GetDpiForMonitor(mon, MDT_EFFECTIVE_DPI, &mut dx, &mut dy).is_ok() && dx > 0 {
            dx
        } else {
            96
        }
    }
}

/// Apply the latest desired [`CueState`] to `hwnd` on its owning UI thread.
fn apply_on_ui_thread(hwnd: HWND, state: &CueState) {
    let CueState::Shown { kind, point, .. } = state else {
        // SAFETY: our own window on its owning thread.
        let _ = unsafe { ShowWindow(hwnd, SW_HIDE) };
        return;
    };
    let dpi = dpi_at(*point);
    let Some(rect) = cue::placement(*point, dpi) else {
        let _ = unsafe { ShowWindow(hwnd, SW_HIDE) };
        return;
    };
    let pixels = cue::render_bgra(rect.size, *kind);
    let bmi = BITMAPINFO {
        bmiHeader: BITMAPINFOHEADER {
            biSize: size_of::<BITMAPINFOHEADER>() as u32,
            biWidth: rect.size,
            // Negative height creates a top-down DIB matching `render_bgra` row order.
            biHeight: -rect.size,
            biPlanes: 1,
            biBitCount: 32,
            biCompression: BI_RGB.0,
            ..Default::default()
        },
        ..Default::default()
    };
    // SAFETY: temporary memory DC and 32-bit top-down DIB created, uploaded
    // through UpdateLayeredWindow, and freed on this thread before returning.
    unsafe {
        let mem_dc = CreateCompatibleDC(None);
        if mem_dc.is_invalid() {
            return;
        }
        let mut bits: *mut c_void = std::ptr::null_mut();
        let Ok(bmp) = CreateDIBSection(Some(mem_dc), &bmi, DIB_RGB_COLORS, &mut bits, None, 0) else {
            let _ = DeleteDC(mem_dc);
            return;
        };
        if !bits.is_null() {
            std::ptr::copy_nonoverlapping(pixels.as_ptr(), bits as *mut u8, pixels.len());
            let old = SelectObject(mem_dc, HGDIOBJ(bmp.0));
            let dst = POINT {
                x: rect.left,
                y: rect.top,
            };
            let sz = SIZE {
                cx: rect.size,
                cy: rect.size,
            };
            let src = POINT { x: 0, y: 0 };
            let blend = BLENDFUNCTION {
                BlendOp: AC_SRC_OVER as u8,
                BlendFlags: 0,
                SourceConstantAlpha: 255,
                AlphaFormat: AC_SRC_ALPHA as u8,
            };
            let _ = UpdateLayeredWindow(
                hwnd,
                None,
                Some(&dst),
                Some(&sz),
                Some(mem_dc),
                Some(&src),
                COLORREF(0),
                Some(&blend),
                ULW_ALPHA,
            );
            let _ = SetWindowPos(
                hwnd,
                Some(HWND_TOPMOST),
                rect.left,
                rect.top,
                rect.size,
                rect.size,
                SWP_NOACTIVATE | SWP_SHOWWINDOW,
            );
            let _ = SelectObject(mem_dc, old);
        }
        let _ = DeleteObject(HGDIOBJ(bmp.0));
        let _ = DeleteDC(mem_dc);
    }
}

/// Live Win32 target-cue window handle owned by a background UI thread.
pub struct WindowCue {
    hwnd: isize,
    shared: Arc<Shared>,
    thread: Option<JoinHandle<()>>,
}

impl WindowCue {
    /// Start the cue thread and create the capture-excluded overlay window.
    pub fn start() -> Result<Self, String> {
        let shared = Arc::new(Shared::new());
        let ui_shared = Arc::clone(&shared);
        let (ready_tx, ready_rx) = channel::<Result<isize, String>>();
        let handle = std::thread::Builder::new()
            .name("freefall-target-cue".into())
            .spawn(move || {
                // SAFETY: creates and pumps a plain Win32 popup window owned by this thread.
                unsafe {
                    let instance = match GetModuleHandleW(None) {
                        Ok(h) => h,
                        Err(e) => {
                            let _ = ready_tx.send(Err(format!("cue: module handle: {e}")));
                            return;
                        }
                    };
                    let class = w!("FreefallTargetCue");
                    let wc = WNDCLASSW {
                        lpfnWndProc: Some(wndproc),
                        hInstance: instance.into(),
                        lpszClassName: class,
                        ..Default::default()
                    };
                    // Already-registered class returns 0; CreateWindowExW still uses it.
                    let _ = RegisterClassW(&wc);
                    let ex_style =
                        WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TOPMOST;
                    let hwnd = match CreateWindowExW(
                        ex_style,
                        class,
                        w!("Freefall Target Cue"),
                        WS_POPUP,
                        0,
                        0,
                        1,
                        1,
                        None,
                        None,
                        Some(instance.into()),
                        None,
                    ) {
                        Ok(h) => h,
                        Err(e) => {
                            let _ = ready_tx.send(Err(format!("cue: create window: {e}")));
                            return;
                        }
                    };
                    // Fail closed: never show a cue that cannot be excluded from capture.
                    if let Err(e) = SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE) {
                        let _ = DestroyWindow(hwnd);
                        let _ = ready_tx.send(Err(format!("cue: WDA_EXCLUDEFROMCAPTURE failed: {e}")));
                        return;
                    }
                    let _ = ready_tx.send(Ok(hwnd.0 as isize));

                    let mut msg = MSG::default();
                    while hooks::pumped(GetMessageW(&mut msg, None, 0, 0).0) == Pumped::Message {
                        if msg.message == WM_APP_UPDATE {
                            let (seq, state) = match ui_shared.desired.lock() {
                                Ok(g) => (g.0, g.1.clone()),
                                Err(_) => break,
                            };
                            apply_on_ui_thread(hwnd, &state);
                            if let Ok(mut done) = ui_shared.applied.0.lock() {
                                *done = seq;
                                ui_shared.applied.1.notify_all();
                            }
                            continue;
                        }
                        let _ = TranslateMessage(&msg);
                        DispatchMessageW(&msg);
                    }
                }
            })
            .map_err(|e| format!("cue: thread: {e}"))?;

        let hwnd = ready_rx
            .recv_timeout(Duration::from_secs(5))
            .map_err(|_| "cue: startup timed out".to_string())??;
        Ok(WindowCue {
            hwnd,
            shared,
            thread: Some(handle),
        })
    }

    /// Wait until all cue updates submitted so far have been rendered by the UI thread.
    pub fn wait_applied(&self, timeout: Duration) -> bool {
        let target = match self.shared.desired.lock() {
            Ok(g) => g.0,
            Err(_) => return false,
        };
        let deadline = Instant::now() + timeout;
        let Ok(mut done) = self.shared.applied.0.lock() else {
            return false;
        };
        while *done < target {
            let left = deadline.saturating_duration_since(Instant::now());
            if left.is_zero() {
                return false;
            }
            let Ok((g, _)) = self.shared.applied.1.wait_timeout(done, left) else {
                return false;
            };
            done = g;
        }
        true
    }

    /// Whether the Win32 overlay window is currently visible.
    pub fn is_visible(&self) -> bool {
        // SAFETY: queries visibility of our own live window handle.
        unsafe { IsWindowVisible(HWND(self.hwnd as *mut c_void)).as_bool() }
    }

    /// Current display affinity reported by Windows (`WDA_EXCLUDEFROMCAPTURE.0` when active).
    pub fn display_affinity(&self) -> Option<u32> {
        let mut affinity = 0u32;
        // SAFETY: queries display affinity of our own live window handle.
        unsafe { GetWindowDisplayAffinity(HWND(self.hwnd as *mut c_void), &mut affinity) }
            .ok()
            .map(|()| affinity)
    }
}

impl CueSink for WindowCue {
    fn apply(&mut self, state: &CueState) {
        if let Ok(mut g) = self.shared.desired.lock() {
            g.0 += 1;
            g.1 = state.clone();
        }
        // SAFETY: posts our private message to the cue window's message loop.
        let _ = unsafe {
            PostMessageW(
                Some(HWND(self.hwnd as *mut c_void)),
                WM_APP_UPDATE,
                WPARAM(0),
                LPARAM(0),
            )
        };
    }
}

impl Drop for WindowCue {
    fn drop(&mut self) {
        // SAFETY: closes our own cue window so its thread exits cleanly.
        let _ = unsafe { PostMessageW(Some(HWND(self.hwnd as *mut c_void)), WM_CLOSE, WPARAM(0), LPARAM(0)) };
        if let Some(handle) = self.thread.take() {
            let _ = handle.join();
        }
    }
}
