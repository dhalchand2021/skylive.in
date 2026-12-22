//! Discovering the bound browser or Electron app's loopback Chrome DevTools
//! endpoint on Windows: the loopback ports listening in the bound process
//! (same pid and start time, never another browser profile or process), a
//! DevTools answer (`/json/version`), and the page whose title matches the
//! bound Chromium window (the active tab; never a background tab).
//!
//! The page itself is read over the loopback page WebSocket with the core
//! mapping (`freefall_client_core::dom`); this module only discovers, keeps
//! the connection and converts a DOM row's frame rect back to viewport CSS
//! pixels for a click, focus or typing inside the page.

use std::ffi::c_void;
use std::time::{Duration, Instant};

use freefall_client_core::dom::{self as web, Cdp, Viewport};
use freefall_client_core::privacy::{AxNode, TargetBinding};
use windows::Win32::NetworkManagement::IpHelper::{
    GetExtendedTcpTable, MIB_TCP6ROW_OWNER_PID, MIB_TCPROW_OWNER_PID, TCP_TABLE_OWNER_PID_LISTENER,
};

use super::probe;
use crate::winlist;

/// How long one loopback probe may take (a refused connection answers at
/// once; a DevTools server answers in a few milliseconds).
const PROBE_TIMEOUT: Duration = Duration::from_millis(150);
/// How long one page read or action may take.
pub const READ_TIMEOUT: Duration = Duration::from_millis(800);
const MAX_PORTS: usize = 12;
const AF_INET: u32 = 2;
const AF_INET6: u32 = 23;
const ERROR_INSUFFICIENT_BUFFER: u32 = 122;

unsafe fn table<T>(family: u32, pick: impl Fn(&T) -> Option<u16>, ports: &mut Vec<u16>) {
    let mut size = 0u32;
    // SAFETY: a size query, no buffer is written.
    let rc = unsafe { GetExtendedTcpTable(None, &mut size, false, family, TCP_TABLE_OWNER_PID_LISTENER, 0) };
    if rc != ERROR_INSUFFICIENT_BUFFER || size < 4 {
        return;
    }
    let words = (size as usize).div_ceil(4);
    let mut buf: Vec<u32> = vec![0; words];
    let mut size2 = (words * 4) as u32;
    // SAFETY: buf holds at least `size` bytes and outlives the call.
    let rc = unsafe {
        GetExtendedTcpTable(
            Some(buf.as_mut_ptr() as *mut c_void),
            &mut size2,
            false,
            family,
            TCP_TABLE_OWNER_PID_LISTENER,
            0,
        )
    };
    if rc != 0 {
        return;
    }
    // SAFETY: the table starts with its row count, then rows of T.
    unsafe {
        let count = *buf.as_ptr() as usize;
        let rows = (buf.as_ptr() as *const u8).add(4) as *const T;
        if count > 4096 {
            return;
        }
        let rows = std::slice::from_raw_parts(rows, count);
        for r in rows {
            if let Some(port) = pick(r)
                && port != 0
            {
                ports.push(port);
            }
        }
    }
}

/// Loopback TCP ports listening in the process `pid` (127.0.0.0/8 or
/// 0.0.0.0 for IPv4, ::1 or :: for IPv6), sorted and deduplicated.
pub fn loopback_listeners(pid: u32) -> Vec<u16> {
    let mut ports: Vec<u16> = Vec::new();
    // SAFETY: the helper only reads the system's TCP listener table.
    unsafe {
        table::<MIB_TCPROW_OWNER_PID>(
            AF_INET,
            |r| {
                if r.dwOwningPid != pid || r.dwState != 2 {
                    return None;
                }
                let addr = r.dwLocalAddr;
                if addr != 0 && (addr & 0xFF) != 127 {
                    return None;
                }
                Some(u16::from_be((r.dwLocalPort & 0xFFFF) as u16))
            },
            &mut ports,
        );
        table::<MIB_TCP6ROW_OWNER_PID>(
            AF_INET6,
            |r| {
                if r.dwOwningPid != pid || r.dwState != 2 {
                    return None;
                }
                let a = r.ucLocalAddr;
                let any = a.iter().all(|&b| b == 0);
                let loopback = a[..15].iter().all(|&b| b == 0) && a[15] == 1;
                if !any && !loopback {
                    return None;
                }
                Some(u16::from_be((r.dwLocalPort & 0xFFFF) as u16))
            },
            &mut ports,
        );
    }
    ports.sort_unstable();
    ports.dedup();
    ports.truncate(MAX_PORTS);
    ports
}

/// The bound page's open DevTools connection and its last read.
pub struct WebDom {
    pub target: TargetBinding,
    pub port: u16,
    pub page_id: String,
    pub page_title: String,
    /// The page's current URL (observation binding and per-domain policy).
    pub page_url: String,
    /// The bound top-level window (the page's active tab's window).
    pub hwnd: isize,
    conn: Cdp,
    /// The DOM rows of the last read, in frame pixels.
    pub rows: Vec<AxNode>,
    /// The viewport's rectangle in frame pixels.
    pub viewport_frame: [i64; 4],
    /// The page's own metrics (CSS pixels).
    pub vp: Viewport,
    pub read_at: Instant,
}

impl WebDom {
    /// Find and open the bound page's endpoint: the loopback ports listening
    /// in the bound process, a Chromium DevTools answer, and the page target
    /// matching the bound Chromium window's title. None when the app has no
    /// endpoint or when no page matches (never a guess at another tab).
    pub fn discover(target: TargetBinding, region: [f64; 4], frame: [u32; 2]) -> Option<WebDom> {
        if probe::start_time(target.pid) != Some(target.start_time) {
            return None;
        }
        let ports = loopback_listeners(target.pid);
        if ports.is_empty() {
            return None;
        }
        let windows: Vec<(isize, String)> = probe::windows()
            .into_iter()
            .filter(|(h, w)| {
                w.owner == target
                    && w.on_screen
                    && w.rect[2] > 0.0
                    && w.rect[3] > 0.0
                    && winlist::is_chromium_class(&probe::class_name(probe::hwnd(*h)))
            })
            .filter_map(|(h, w)| {
                let title = probe::title(h);
                web::frame_rect(w.rect, region, frame)?;
                (!title.trim().is_empty()).then_some((h, title))
            })
            .collect();
        if windows.is_empty() {
            return None;
        }
        for port in ports {
            if web::devtools_version(port, PROBE_TIMEOUT).is_err() {
                continue;
            }
            let Ok(pages) = web::page_targets(port, PROBE_TIMEOUT) else {
                continue;
            };
            if pages.is_empty() {
                continue;
            }
            for (hwnd, title) in &windows {
                let Some(page) = web::bound_page(&pages, title) else {
                    continue;
                };
                let Ok(mut conn) = Cdp::connect(port, &page.ws_path, PROBE_TIMEOUT) else {
                    continue;
                };
                let Ok(vp) = web::read_viewport(&mut conn, READ_TIMEOUT) else {
                    continue;
                };
                return Some(WebDom {
                    target,
                    port,
                    page_id: page.id.clone(),
                    page_title: page.title.clone(),
                    page_url: page.url.clone(),
                    hwnd: *hwnd,
                    conn,
                    rows: Vec::new(),
                    viewport_frame: [0; 4],
                    vp,
                    read_at: Instant::now(),
                });
            }
        }
        None
    }

    /// Read the bound page again through the open connection. `viewport_frame`
    /// is the page viewport's rectangle in the frame when OS accessibility
    /// gives it (the page's own `window.screenLeft` may be the outer window).
    pub fn refresh(
        &mut self,
        region: [f64; 4],
        frame: [u32; 2],
        window_frame: [i64; 4],
        viewport_frame: Option<[i64; 4]>,
    ) -> Result<(), String> {
        let (rows, view, vp) = web::read_page_in(
            &mut self.conn,
            READ_TIMEOUT,
            region,
            frame,
            window_frame,
            viewport_frame,
            self.target,
        )?;
        self.rows = rows;
        self.viewport_frame = view;
        self.vp = vp;
        self.read_at = Instant::now();
        Ok(())
    }

    /// The viewport centre of a DOM row in CSS pixels (what the page's own
    /// input events take).
    pub fn css_center(&self, node: &AxNode) -> [f64; 2] {
        let r = node.rect;
        let x = r[0] as f64 + r[2] as f64 / 2.0;
        let y = r[1] as f64 + r[3] as f64 / 2.0;
        let v = self.viewport_frame;
        [
            (x - v[0] as f64) / (v[2] as f64).max(1.0) * self.vp.width,
            (y - v[1] as f64) / (v[3] as f64).max(1.0) * self.vp.height,
        ]
    }

    pub fn press(&mut self, node: &AxNode, timeout: Duration) -> Result<(), String> {
        let [x, y] = self.css_center(node);
        web::press(&mut self.conn, x, y, timeout)
    }

    pub fn focus(&mut self, backend_id: i64, timeout: Duration) -> Result<(), String> {
        web::focus(&mut self.conn, backend_id, timeout)
    }

    pub fn insert(&mut self, backend_id: i64, text: &str, timeout: Duration) -> Result<(), String> {
        web::insert(&mut self.conn, backend_id, text, timeout)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn our_own_loopback_listeners_are_found_and_a_missing_process_has_none() {
        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        let ports = loopback_listeners(std::process::id());
        assert!(ports.contains(&port), "our listener {port} not in {ports:?}");
        assert!(loopback_listeners(0).is_empty());
    }
}
