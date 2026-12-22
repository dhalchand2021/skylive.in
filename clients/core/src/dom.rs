//! Web page perception for the bound browser or Electron target: a loopback
//! Chrome DevTools endpoint already enabled for that app instance (or
//! Chromium's accessibility tree read through UI Automation) mapped into the
//! same normalized nodes as the element table.
//!
//! Only the bound tab or window is read: the caller finds the loopback port
//! owned by the target process and the page whose title matches the bound
//! window; this module never follows a URL that names another host, another
//! port or another path, reads the main frame only (never a cross-origin
//! iframe) and never navigates or evaluates anything that changes the page.
//!
//! Privacy: password fields and other secure fields (`input[type=password]`,
//! `autocomplete` one-time-code / card fields) are marked `secure` and their
//! values are never put in a node; the element table drops them and
//! everything under them, as it does for UI Automation's `IsPassword`.
//! Shadow DOM content is flattened into the ordinary page tree in reading
//! order. Semantic locators (`role=button[name="Send"]`, else `#id` or
//! `[data-testid=...]`) travel next to each element for the brain.

use std::collections::{HashMap, HashSet};
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::time::{Duration, Instant};

use serde_json::{Value, json};
use tungstenite::{Message, WebSocket};

use crate::privacy::{AxNode, TargetBinding};

/// Longest semantic locator sent to the brain.
pub const MAX_LOCATOR: usize = 160;
/// Longest element name, ARIA text or value kept in a node.
pub const MAX_TEXT: usize = 200;
const MAX_HTTP_BYTES: usize = 128 * 1024;
const MAX_CDP_BYTES: usize = 16 * 1024 * 1024;
const MAX_AX_NODES: usize = 6000;
const MAX_SNAP_NODES: usize = 60_000;
const MAX_DEPTH: usize = 80;
const MAX_PAGES: usize = 64;
const MAX_VIEWPORT_CSS: f64 = 20_000.0;

/// Where the bound page's viewport sits: the page's own metrics (CSS pixels)
/// and the viewport's top-left on the screen (CSS pixels).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Viewport {
    pub scroll_x: f64,
    pub scroll_y: f64,
    pub width: f64,
    pub height: f64,
    pub dpr: f64,
    pub screen_left: f64,
    pub screen_top: f64,
}

impl Viewport {
    /// The object the page returned for the one read-only expression this
    /// module evaluates: scroll offsets, viewport size, device pixel ratio and
    /// the viewport's screen position.
    pub fn parse(v: &Value) -> Option<Viewport> {
        let num = |k: &str| v.get(k).and_then(Value::as_f64).filter(|x| x.is_finite());
        let vp = Viewport {
            scroll_x: num("scrollX")?,
            scroll_y: num("scrollY")?,
            width: num("innerWidth")?,
            height: num("innerHeight")?,
            dpr: num("devicePixelRatio")?,
            screen_left: num("screenLeft")?,
            screen_top: num("screenTop")?,
        };
        let ok = vp.width >= 1.0
            && vp.height >= 1.0
            && vp.width <= MAX_VIEWPORT_CSS
            && vp.height <= MAX_VIEWPORT_CSS
            && vp.dpr >= 0.5
            && vp.dpr <= 8.0
            && vp.scroll_x.abs() <= MAX_VIEWPORT_CSS * 50.0
            && vp.scroll_y.abs() <= MAX_VIEWPORT_CSS * 50.0
            && vp.screen_left.abs() <= 100_000.0
            && vp.screen_top.abs() <= 100_000.0;
        ok.then_some(vp)
    }

    /// The viewport's rectangle on the screen in physical pixels (the client
    /// is per-monitor DPI aware, so global points are physical pixels).
    pub fn screen_rect(&self) -> [f64; 4] {
        [
            self.screen_left * self.dpr,
            self.screen_top * self.dpr,
            self.width * self.dpr,
            self.height * self.dpr,
        ]
    }

    /// The viewport's rectangle in the pixels of `frame`, which shows
    /// `region` (global points).
    pub fn frame_rect(&self, region: [f64; 4], frame: [u32; 2]) -> Option<[i64; 4]> {
        frame_rect(self.screen_rect(), region, frame)
    }
}

/// A screen rectangle (`[x, y, w, h]` in physical pixels) in the pixels of
/// `frame`, which shows `region` (global points).
pub fn frame_rect(screen: [f64; 4], region: [f64; 4], frame: [u32; 2]) -> Option<[i64; 4]> {
    if region[2] <= 0.0 || region[3] <= 0.0 || frame[0] == 0 || frame[1] == 0 {
        return None;
    }
    let sx = frame[0] as f64 / region[2];
    let sy = frame[1] as f64 / region[3];
    Some([
        ((screen[0] - region[0]) * sx).round() as i64,
        ((screen[1] - region[1]) * sy).round() as i64,
        (screen[2] * sx).round() as i64,
        (screen[3] * sy).round() as i64,
    ])
}

/// The viewport stays inside the bound window's frame rectangle (`[x, y, w,
/// h]`): a viewport that is not (another display's or a stale mapping)
/// refuses the DOM path, so a mis-mapped page is never sent.
pub fn rect_inside(inner: [i64; 4], outer: [i64; 4]) -> bool {
    let (x, y, w, h) = (inner[0], inner[1], inner[2], inner[3]);
    w >= 40
        && h >= 20
        && x >= outer[0] - 2
        && y >= outer[1] - 2
        && x + w <= outer[0] + outer[2] + 2
        && y + h <= outer[1] + outer[3] + 2
}

// ----------------------------------------------------------- devtools HTTP

fn is_chunked(head: &str) -> bool {
    head.lines().any(|l| {
        let l = l.to_ascii_lowercase();
        l.starts_with("transfer-encoding:") && l.contains("chunked")
    })
}

fn content_length(head: &str) -> Option<usize> {
    head.lines().find_map(|l| {
        let l = l.to_ascii_lowercase();
        l.strip_prefix("content-length:").and_then(|v| v.trim().parse().ok())
    })
}

fn dechunk(body: &[u8]) -> Result<Vec<u8>, String> {
    let mut out = Vec::new();
    let mut i = 0;
    loop {
        let rest = &body[i..];
        let line_end = rest
            .windows(2)
            .position(|w| w == b"\r\n")
            .ok_or("chunked answer cut short")?;
        let size_text = std::str::from_utf8(&rest[..line_end]).map_err(|_| "bad chunk size")?;
        let size = usize::from_str_radix(size_text.split(';').next().unwrap_or("").trim(), 16)
            .map_err(|_| "bad chunk size")?;
        i += line_end + 2;
        if size == 0 {
            break;
        }
        if i + size + 2 > body.len() {
            return Err("chunked answer cut short".into());
        }
        out.extend_from_slice(&body[i..i + size]);
        i += size + 2;
    }
    Ok(out)
}

/// Read one bounded HTTP answer (1.1, no redirects) and return its JSON body.
fn read_http(stream: &mut TcpStream, deadline: Instant) -> Result<Value, String> {
    let mut buf = Vec::new();
    let mut chunk = [0u8; 4096];
    let mut header_end = None;
    loop {
        if buf.len() > MAX_HTTP_BYTES {
            return Err("devtools answer is too large".into());
        }
        let left = deadline.saturating_duration_since(Instant::now());
        if left.is_zero() {
            return Err("devtools timeout".into());
        }
        let _ = stream.set_read_timeout(Some(left.max(Duration::from_millis(1))));
        match stream.read(&mut chunk) {
            Ok(0) => break,
            Ok(n) => {
                buf.extend_from_slice(&chunk[..n]);
                if header_end.is_none() {
                    header_end = buf.windows(4).position(|w| w == b"\r\n\r\n").map(|p| p + 4);
                }
                if let Some(end) = header_end {
                    let head = String::from_utf8_lossy(&buf[..end]).to_ascii_lowercase();
                    if let Some(n) = content_length(&head)
                        && buf.len() >= end + n
                    {
                        break;
                    }
                }
            }
            Err(e) if e.kind() == std::io::ErrorKind::Interrupted => continue,
            Err(e) => return Err(format!("devtools read: {e}")),
        }
    }
    let end = header_end.ok_or("devtools answer without headers")?;
    let head = String::from_utf8_lossy(&buf[..end]).into_owned();
    let status = head.lines().next().unwrap_or("");
    let mut parts = status.split_whitespace();
    let _proto = parts.next();
    let code = parts
        .next()
        .and_then(|c| c.parse::<u16>().ok())
        .ok_or("devtools answer without a status")?;
    if code != 200 {
        return Err(format!("devtools status {code}"));
    }
    let lower = head.to_ascii_lowercase();
    let body = if is_chunked(&lower) {
        dechunk(&buf[end..])?
    } else if let Some(n) = content_length(&lower) {
        if buf.len() < end + n {
            return Err("devtools answer cut short".into());
        }
        buf[end..end + n].to_vec()
    } else {
        buf[end..].to_vec()
    };
    let text = String::from_utf8_lossy(&body);
    serde_json::from_str(text.trim()).map_err(|e| format!("devtools answer is not JSON: {e}"))
}

/// GET `path` from the loopback DevTools HTTP server on `port` (127.0.0.1
/// only; never a remote host, never a redirect).
pub fn http_get(port: u16, path: &str, timeout: Duration) -> Result<Value, String> {
    if !path.starts_with('/') || path.contains(['\r', '\n', ' ']) {
        return Err("bad devtools path".into());
    }
    let deadline = Instant::now() + timeout;
    let addr = SocketAddr::from(([127, 0, 0, 1], port));
    let mut stream = TcpStream::connect_timeout(&addr, timeout).map_err(|e| format!("devtools connect: {e}"))?;
    let left = deadline.saturating_duration_since(Instant::now());
    let _ = stream.set_write_timeout(Some(left.max(Duration::from_millis(1))));
    let req = format!(
        "GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\nAccept: application/json\r\n\r\n"
    );
    stream
        .write_all(req.as_bytes())
        .map_err(|e| format!("devtools request: {e}"))?;
    let _ = stream.flush();
    read_http(&mut stream, deadline)
}

/// Whether a loopback DevTools server answers on `port`: `/json/version`
/// names a Chromium browser (Chrome, Edge, Chromium, Electron, Vivaldi) and its
/// protocol version.
pub fn devtools_version(port: u16, timeout: Duration) -> Result<Value, String> {
    let v = http_get(port, "/json/version", timeout)?;
    let browser = v.get("Browser").and_then(Value::as_str).unwrap_or("");
    let protocol = v.get("Protocol-Version").and_then(Value::as_str).unwrap_or("");
    let ws = v.get("webSocketDebuggerUrl").and_then(Value::as_str).unwrap_or("");
    if browser.is_empty() || protocol.is_empty() || ws.is_empty() {
        return Err("not a Chrome DevTools endpoint".into());
    }
    let lower = browser.to_ascii_lowercase();
    let chromium = ["chrome", "chromium", "electron", "edg", "headlesschrome", "vivaldi"]
        .iter()
        .any(|n| lower.contains(n));
    if !chromium {
        return Err("not a Chromium DevTools endpoint".into());
    }
    Ok(v)
}

/// One page target a DevTools server lists: its title and URL and the path of
/// its page WebSocket on the same loopback port.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PageTarget {
    pub id: String,
    pub title: String,
    pub url: String,
    pub ws_path: String,
}

/// The page WebSocket path of a target URL when it is on the same loopback
/// port and is a page target (`/devtools/page/<id>`): any other host, port
/// or path is refused, never followed.
pub fn loopback_page_ws(url: &str, port: u16) -> Option<String> {
    let rest = url.strip_prefix("ws://")?;
    let (authority, path) = rest.split_once('/')?;
    let path = format!("/{path}");
    if !path.starts_with("/devtools/page/") || path.contains([' ', '\r', '\n']) {
        return None;
    }
    let (host, p) = authority.rsplit_once(':')?;
    if p.parse::<u16>().ok()? != port {
        return None;
    }
    if !matches!(
        host.to_ascii_lowercase().as_str(),
        "127.0.0.1" | "localhost" | "[::1]" | "::1"
    ) {
        return None;
    }
    Some(path)
}

/// The page targets of the loopback DevTools server on `port`: ordinary
/// web pages only (http, https or file), never browser-internal pages
/// (chrome://, devtools://, extensions) and never a target whose WebSocket
/// names another host.
pub fn page_targets(port: u16, timeout: Duration) -> Result<Vec<PageTarget>, String> {
    let list = http_get(port, "/json/list", timeout)?;
    let arr = list.as_array().ok_or("devtools targets are not a list")?;
    let mut out = Vec::new();
    for t in arr.iter().take(MAX_PAGES) {
        if t.get("type").and_then(Value::as_str) != Some("page") {
            continue;
        }
        let title = t.get("title").and_then(Value::as_str).unwrap_or("").to_string();
        let url = t.get("url").and_then(Value::as_str).unwrap_or("").to_string();
        let id = t.get("id").and_then(Value::as_str).unwrap_or("").to_string();
        let ws = t.get("webSocketDebuggerUrl").and_then(Value::as_str).unwrap_or("");
        let Some(ws_path) = loopback_page_ws(ws, port) else {
            continue;
        };
        if !(url.starts_with("http://") || url.starts_with("https://") || url.starts_with("file://")) {
            continue;
        }
        out.push(PageTarget {
            id,
            title,
            url,
            ws_path,
        });
    }
    Ok(out)
}

const BROWSER_SUFFIXES: [&str; 10] = [
    "Google Chrome",
    "Chrome Canary",
    "Chrome",
    "Chromium",
    "Microsoft\u{200B} Edge",
    "Microsoft Edge",
    "Edge",
    "Vivaldi",
    "Brave",
    "Opera",
];

fn exact_title(window_title: &str, page_title: &str) -> bool {
    let p = page_title.trim();
    if p.is_empty() {
        return false;
    }
    let w = window_title.trim();
    if w == p {
        return true;
    }
    for suffix in BROWSER_SUFFIXES {
        if let Some(head) = w.strip_suffix(suffix) {
            let head = head.trim_end().trim_end_matches(['-', '—', '–', '|']).trim_end();
            if head == p {
                return true;
            }
        }
    }
    false
}

/// The page target of the bound window: the active tab, never a background
/// one. A browser window's title is the active tab's title (a browser adds
/// " - <Browser>"; an Electron app its own name). Two matching pages or
/// none are refused (None), so another tab is never read. A single page
/// target is the app's only page: it is used whatever its window title.
/// `pages` are the web page targets of the target's own DevTools endpoint.
pub fn bound_page<'a>(pages: &'a [PageTarget], window_title: &str) -> Option<&'a PageTarget> {
    if pages.is_empty() {
        return None;
    }
    if pages.len() == 1 {
        return Some(&pages[0]);
    }
    let exact: Vec<&PageTarget> = pages.iter().filter(|p| exact_title(window_title, &p.title)).collect();
    if exact.len() == 1 {
        return Some(exact[0]);
    }
    if exact.len() > 1 {
        return None;
    }
    let w = window_title.trim();
    let loose: Vec<&PageTarget> = pages
        .iter()
        .filter(|p| {
            let t = p.title.trim();
            !t.is_empty()
                && w.strip_prefix(t)
                    .is_some_and(|rest| rest.starts_with(" - ") || rest.starts_with(" — ") || rest.starts_with(" | "))
        })
        .collect();
    (loose.len() == 1).then(|| loose[0])
}

// --------------------------------------------------------------- CDP socket

/// One DevTools page socket on loopback: JSON-RPC calls with ids, bounded
/// answers and a deadline per call. A timed-out read ends the connection
/// (the caller drops it and discovers again), since Windows leaves a socket
/// that timed out in an indeterminate state.
pub struct Cdp {
    ws: WebSocket<TcpStream>,
    next: u64,
}

impl Cdp {
    pub fn connect(port: u16, path: &str, timeout: Duration) -> Result<Cdp, String> {
        if !path.starts_with("/devtools/page/") || path.contains([' ', '\r', '\n']) {
            return Err("bad devtools page path".into());
        }
        let addr = SocketAddr::from(([127, 0, 0, 1], port));
        let stream = TcpStream::connect_timeout(&addr, timeout).map_err(|e| format!("devtools page connect: {e}"))?;
        let _ = stream.set_nodelay(true);
        let _ = stream.set_read_timeout(Some(timeout.max(Duration::from_millis(1))));
        let _ = stream.set_write_timeout(Some(timeout.max(Duration::from_millis(1))));
        let url = format!("ws://127.0.0.1:{port}{path}");
        let (ws, _) =
            tungstenite::client::client(url.as_str(), stream).map_err(|e| format!("devtools page handshake: {e}"))?;
        Ok(Cdp { ws, next: 0 })
    }

    fn wait_left(&mut self, deadline: Instant) -> Result<(), String> {
        let left = deadline.saturating_duration_since(Instant::now());
        if left.is_zero() {
            return Err("devtools timeout".into());
        }
        self.ws
            .get_mut()
            .set_read_timeout(Some(left.max(Duration::from_millis(1))))
            .map_err(|e| format!("devtools timeout: {e}"))
    }

    /// One JSON-RPC call: the answer with its id, skipping events and other
    /// answers. An error answer is an error.
    pub fn call(&mut self, method: &str, params: Value, timeout: Duration) -> Result<Value, String> {
        let deadline = Instant::now() + timeout;
        self.next += 1;
        let id = self.next;
        let text = json!({ "id": id, "method": method, "params": params }).to_string();
        self.wait_left(deadline)?;
        self.ws
            .send(Message::text(text))
            .map_err(|e| format!("devtools send: {e}"))?;
        let mut bytes = 0usize;
        loop {
            self.wait_left(deadline)?;
            let msg = self.ws.read().map_err(|e| format!("devtools read: {e}"))?;
            match msg {
                Message::Text(t) => {
                    bytes += t.len();
                    if bytes > MAX_CDP_BYTES {
                        return Err("devtools answer is too large".into());
                    }
                    let Ok(v) = serde_json::from_str::<Value>(t.as_str()) else {
                        continue;
                    };
                    if v.get("id").and_then(Value::as_u64) != Some(id) {
                        continue;
                    }
                    if let Some(err) = v.get("error") {
                        let m = err.get("message").and_then(Value::as_str).unwrap_or("unknown");
                        return Err(format!("devtools error: {m}"));
                    }
                    return v
                        .get("result")
                        .cloned()
                        .ok_or_else(|| "devtools answer without a result".into());
                }
                Message::Ping(p) => {
                    let _ = self.ws.send(Message::Pong(p));
                }
                Message::Close(_) => return Err("devtools closed the page".into()),
                _ => {}
            }
        }
    }
}

/// The one read-only expression the page evaluates: its viewport metrics and
/// where that viewport sits on the screen (CSS pixels).
pub const VIEWPORT_JS: &str = "({ scrollX: window.scrollX, scrollY: window.scrollY, innerWidth: window.innerWidth, innerHeight: window.innerHeight, devicePixelRatio: window.devicePixelRatio, screenLeft: (typeof window.screenLeft === 'number' && isFinite(window.screenLeft)) ? window.screenLeft : window.screenX, screenTop: (typeof window.screenTop === 'number' && isFinite(window.screenTop)) ? window.screenTop : window.screenY })";

/// The page's viewport metrics (CSS pixels), read with the one read-only
/// expression this module evaluates.
pub fn read_viewport(cdp: &mut Cdp, timeout: Duration) -> Result<Viewport, String> {
    let eval = cdp.call(
        "Runtime.evaluate",
        json!({ "expression": VIEWPORT_JS, "returnByValue": true, "awaitPromise": false }),
        timeout,
    )?;
    let vp_value = eval.get("result").and_then(|r| r.get("value")).unwrap_or(&Value::Null);
    Viewport::parse(vp_value).ok_or_else(|| "web_dom: no usable viewport".to_string())
}

/// Read the bound page once: its viewport, its DOM snapshot (main frame
/// only, shadow roots included) and its accessibility tree, mapped into the
/// normalized nodes of the element table. Read-only: no navigation and no
/// expression that changes the page.
pub fn read_page(
    cdp: &mut Cdp,
    timeout: Duration,
    region: [f64; 4],
    frame: [u32; 2],
    window_frame: [i64; 4],
    binding: TargetBinding,
) -> Result<(Vec<AxNode>, [i64; 4], Viewport), String> {
    read_page_in(cdp, timeout, region, frame, window_frame, None, binding)
}

/// [`read_page`] with the page viewport's rectangle in the frame when the
/// OS accessibility tree gives it (more exact than `window.screenLeft`).
pub fn read_page_in(
    cdp: &mut Cdp,
    timeout: Duration,
    region: [f64; 4],
    frame: [u32; 2],
    window_frame: [i64; 4],
    viewport_frame: Option<[i64; 4]>,
    binding: TargetBinding,
) -> Result<(Vec<AxNode>, [i64; 4], Viewport), String> {
    let _ = cdp.call("Accessibility.enable", json!({}), timeout);
    let _ = cdp.call("DOM.enable", json!({}), timeout);
    let vp = read_viewport(cdp, timeout)?;
    let snapshot = cdp.call(
        "DOMSnapshot.captureSnapshot",
        json!({ "computedStyles": [], "includePaintOrder": false, "includeDOMRects": true }),
        timeout,
    )?;
    let ax = cdp.call("Accessibility.getFullAXTree", json!({}), timeout)?;
    let (nodes, viewport) = nodes_from_cdp_in(
        &ax,
        &snapshot,
        &vp,
        region,
        frame,
        window_frame,
        viewport_frame,
        binding,
    )
    .ok_or("web_dom: the page is not inside the bound window")?;
    Ok((nodes, viewport, vp))
}

/// Press a DOM element at its viewport centre (CSS pixels), left button:
/// the page's own click, never the OS pointer.
pub fn press(cdp: &mut Cdp, x: f64, y: f64, timeout: Duration) -> Result<(), String> {
    for kind in ["mousePressed", "mouseReleased"] {
        cdp.call(
            "Input.dispatchMouseEvent",
            json!({ "type": kind, "x": x, "y": y, "button": "left", "clickCount": 1 }),
            timeout,
        )?;
    }
    Ok(())
}

/// Focus a DOM element by its backend node id (inside the page, no OS
/// focus change).
pub fn focus(cdp: &mut Cdp, backend_id: i64, timeout: Duration) -> Result<(), String> {
    cdp.call("DOM.focus", json!({ "backendNodeId": backend_id }), timeout)?;
    Ok(())
}

/// Focus a DOM field and insert `text` into it as typing does (input events,
/// never the OS keyboard).
pub fn insert(cdp: &mut Cdp, backend_id: i64, text: &str, timeout: Duration) -> Result<(), String> {
    cdp.call("DOM.focus", json!({ "backendNodeId": backend_id }), timeout)?;
    cdp.call("Input.insertText", json!({ "text": text }), timeout)?;
    Ok(())
}

// ------------------------------------------------------------- CDP mapping

/// The normalized role of a Chromium accessibility role (or an ARIA role
/// read through UI Automation), or None when the element is a container or
/// text run the element table does not list.
pub fn role_for(ax_role: &str) -> Option<&'static str> {
    Some(match ax_role {
        "button" | "toggleButton" => "button",
        "link" => "link",
        "textField" | "textArea" | "searchBox" | "textbox" => "field",
        "checkBox" | "checkbox" | "switch" => "checkbox",
        "radioButton" | "radio" => "radio",
        "comboBox" | "combobox" | "popUpButton" => "combobox",
        "slider" | "spinButton" | "spinbutton" => "slider",
        "tab" => "tab",
        "menuItem" | "menuitem" | "menuItemCheckBox" | "menuItemRadio" => "menuitem",
        "gridCell" | "cell" | "columnHeader" | "rowHeader" | "gridcell" => "cell",
        "row" | "listItem" | "listitem" | "option" => "row",
        "heading" | "StaticText" | "staticText" => "text",
        "image" | "img" => "image",
        "RootWebArea" | "document" => "document",
        "dialog" | "alertDialog" | "alertdialog" | "alert" => "group",
        _ => return None,
    })
}

/// The role name a semantic locator uses for a Chromium accessibility role
/// (or an ARIA role); empty when the element is not a locatable role.
pub fn locator_role(ax_role: &str) -> &'static str {
    match ax_role {
        "button" | "toggleButton" => "button",
        "link" => "link",
        "textField" | "textArea" | "textbox" => "textbox",
        "searchBox" | "searchbox" => "searchbox",
        "checkBox" | "checkbox" | "switch" => "checkbox",
        "radioButton" | "radio" => "radio",
        "comboBox" | "combobox" | "popUpButton" => "combobox",
        "slider" | "spinButton" | "spinbutton" => "slider",
        "tab" => "tab",
        "menuItem" | "menuitem" | "menuItemCheckBox" | "menuItemRadio" => "menuitem",
        "gridCell" | "cell" | "columnHeader" | "rowHeader" | "gridcell" => "cell",
        "row" | "listItem" | "listitem" | "option" => "row",
        "heading" => "heading",
        "image" | "img" => "img",
        "RootWebArea" | "document" => "document",
        _ => "",
    }
}

/// The pairs of a UI Automation ARIA properties string (`key=value; ...`),
/// keys in lowercase, empty keys dropped.
pub fn aria_properties(text: &str) -> Vec<(String, String)> {
    let mut out = Vec::new();
    for part in text.split(';').take(64) {
        let Some((k, v)) = part.split_once('=') else {
            continue;
        };
        let k = k.trim().to_ascii_lowercase();
        let v = v.trim();
        if !k.is_empty() && !v.is_empty() {
            out.push((k, v.to_string()));
        }
    }
    out
}

/// One line of printable text, spaces collapsed, at most `max` characters.
pub fn clean_text(text: &str, max: usize) -> String {
    let mut out = String::new();
    let mut count = 0;
    let mut space = false;
    for ch in text.chars() {
        if ch.is_whitespace() || ch.is_control() {
            space = true;
            continue;
        }
        if !ch.is_ascii() && ch.is_control() {
            continue;
        }
        if space && count > 0 {
            if count >= max {
                break;
            }
            out.push(' ');
            count += 1;
        }
        space = false;
        if count >= max {
            break;
        }
        out.push(ch);
        count += 1;
    }
    out.trim().to_string()
}

fn valid_id(id: &str) -> bool {
    !id.is_empty()
        && id.len() <= 80
        && id
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '-' | '_' | ':' | '.'))
}

/// A semantic locator: role and accessible name (`role=button[name="Send"]`),
/// else `#id`, else `[data-testid="..."]`, else the role alone (or the text
/// for a text node). Capped at MAX_LOCATOR.
pub fn semantic_locator(role: &str, name: &str, id: &str, testid: &str) -> Option<String> {
    let escape = |s: &str| s.replace('\\', "\\\\").replace('"', "\\\"");
    let name = clean_text(name, 60);
    let id = clean_text(id, 80);
    let testid = clean_text(testid, 80);
    let loc = if !role.is_empty() && !name.is_empty() {
        format!("role={role}[name=\"{}\"]", escape(&name))
    } else if valid_id(&id) {
        format!("#{id}")
    } else if !testid.is_empty() {
        format!("[data-testid=\"{}\"]", escape(&testid))
    } else if !role.is_empty() {
        format!("role={role}")
    } else if !name.is_empty() {
        format!("text=\"{}\"", escape(&name))
    } else {
        return None;
    };
    Some(loc.chars().take(MAX_LOCATOR).collect())
}

/// A secure field of the page: a password input, or an autocomplete field
/// for one-time codes or card data. Its value is never read or sent.
pub fn is_secure_input(attrs: &[(String, String)]) -> bool {
    for (k, v) in attrs {
        if k == "type" && v.eq_ignore_ascii_case("password") {
            return true;
        }
        if k == "autocomplete" {
            for token in v.split_whitespace() {
                let t = token.to_ascii_lowercase();
                if matches!(
                    t.as_str(),
                    "current-password"
                        | "new-password"
                        | "one-time-code"
                        | "cc-number"
                        | "cc-exp"
                        | "cc-exp-month"
                        | "cc-exp-year"
                        | "cc-csc"
                        | "cc-name"
                        | "cc-type"
                ) {
                    return true;
                }
            }
        }
    }
    false
}

struct SnapNode {
    bounds: Option<[f64; 4]>,
    attrs: Vec<(String, String)>,
}

fn attr<'a>(attrs: &'a [(String, String)], name: &str) -> &'a str {
    attrs
        .iter()
        .find(|(k, _)| k == name)
        .map(|(_, v)| v.as_str())
        .unwrap_or("")
}

fn snapshot_string(strings: &[Value], v: Option<&Value>) -> String {
    match v {
        Some(Value::String(s)) => s.clone(),
        Some(Value::Number(n)) => n
            .as_u64()
            .and_then(|i| strings.get(i as usize))
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_string(),
        _ => String::new(),
    }
}

fn parse_snapshot(snapshot: &Value) -> Option<HashMap<i64, SnapNode>> {
    let doc = snapshot.get("documents")?.as_array()?.first()?; // the main frame only
    let nodes = doc.get("nodes")?;
    let backend = nodes.get("backendNodeId")?.as_array()?;
    let attrs = nodes.get("attributes")?.as_array()?;
    let strings = snapshot
        .get("strings")
        .and_then(Value::as_array)
        .map(|s| s.as_slice())
        .unwrap_or(&[]);
    let n = backend.len().min(attrs.len()).min(MAX_SNAP_NODES);
    let mut bounds: HashMap<usize, [f64; 4]> = HashMap::new();
    if let Some(layout) = doc.get("layout") {
        let idx = layout.get("nodeIndex").and_then(Value::as_array);
        let b = layout.get("bounds").and_then(Value::as_array);
        if let (Some(idx), Some(b)) = (idx, b) {
            for (i, v) in idx.iter().zip(b) {
                let (Some(i), Some(arr)) = (i.as_u64(), v.as_array()) else {
                    continue;
                };
                if arr.len() != 4 {
                    continue;
                }
                let vals: Option<Vec<f64>> = arr.iter().map(Value::as_f64).collect();
                if let Some(v) = vals
                    && v.iter().all(|x| x.is_finite())
                {
                    bounds.insert(i as usize, [v[0], v[1], v[2], v[3]]);
                }
            }
        }
    }
    let mut out = HashMap::new();
    for i in 0..n {
        let Some(id) = backend[i].as_i64() else {
            continue;
        };
        let mut list = Vec::new();
        if let Some(items) = attrs[i].as_array() {
            for pair in items.chunks(2) {
                let k = snapshot_string(strings, pair.first());
                let v = snapshot_string(strings, pair.get(1));
                if k.is_empty() {
                    continue;
                }
                list.push((k.to_ascii_lowercase(), v));
            }
        }
        out.insert(
            id,
            SnapNode {
                bounds: bounds.get(&i).copied(),
                attrs: list,
            },
        );
    }
    Some(out)
}

fn ax_text(v: Option<&Value>) -> String {
    match v {
        Some(Value::String(s)) => s.clone(),
        Some(Value::Object(o)) => o.get("value").and_then(Value::as_str).unwrap_or("").to_string(),
        _ => String::new(),
    }
}

struct AxRec {
    role: String,
    name: String,
    description: String,
    value: String,
    props: Vec<(String, String)>,
    children: Vec<String>,
    backend: Option<i64>,
    ignored: bool,
}

fn prop<'a>(props: &'a [(String, String)], name: &str) -> Option<&'a str> {
    props.iter().find(|(k, _)| k == name).map(|(_, v)| v.as_str())
}

fn parse_ax(ax: &Value) -> Option<HashMap<String, AxRec>> {
    let nodes = ax.get("nodes")?.as_array()?;
    let mut out = HashMap::new();
    for n in nodes.iter().take(MAX_AX_NODES) {
        let Some(id) = n.get("nodeId").and_then(Value::as_str) else {
            continue;
        };
        let mut props = Vec::new();
        if let Some(list) = n.get("properties").and_then(Value::as_array) {
            for p in list {
                let (Some(k), Some(v)) = (
                    p.get("name").and_then(Value::as_str),
                    p.get("value").and_then(Value::as_str),
                ) else {
                    continue;
                };
                props.push((k.to_string(), v.to_string()));
            }
        }
        let children = n
            .get("childIds")
            .and_then(Value::as_array)
            .map(|a| a.iter().filter_map(Value::as_str).map(str::to_string).collect())
            .unwrap_or_default();
        out.insert(
            id.to_string(),
            AxRec {
                role: ax_text(n.get("role")),
                name: ax_text(n.get("name")),
                description: ax_text(n.get("description")),
                value: ax_text(n.get("value")),
                props,
                children,
                backend: n.get("backendDOMNodeId").and_then(Value::as_i64),
                ignored: n.get("ignored").and_then(Value::as_bool).unwrap_or(false),
            },
        );
    }
    Some(out)
}

struct Ctx<'a> {
    snap: &'a HashMap<i64, SnapNode>,
    vp: &'a Viewport,
    scroll_x: f64,
    scroll_y: f64,
    /// The viewport's rectangle in the pixels of the frame (from the OS
    /// accessibility document when available, else the page's own metrics).
    viewport_frame: [i64; 4],
    binding: TargetBinding,
    seen: usize,
}

fn to_frame(rect: [f64; 4], ctx: &Ctx) -> Option<[i64; 4]> {
    let (x, y, w, h) = (rect[0] - ctx.scroll_x, rect[1] - ctx.scroll_y, rect[2], rect[3]);
    if !(x.is_finite() && y.is_finite() && w.is_finite() && h.is_finite()) || w <= 0.0 || h <= 0.0 {
        return None;
    }
    let cx = x + w / 2.0;
    let cy = y + h / 2.0;
    if cx < 0.0 || cy < 0.0 || cx >= ctx.vp.width || cy >= ctx.vp.height {
        return None; // scrolled or clipped outside the viewport: not shown
    }
    let sx = ctx.viewport_frame[2] as f64 / ctx.vp.width;
    let sy = ctx.viewport_frame[3] as f64 / ctx.vp.height;
    if sx <= 0.0 || sy <= 0.0 {
        return None;
    }
    Some([
        (ctx.viewport_frame[0] as f64 + x * sx).round() as i64,
        (ctx.viewport_frame[1] as f64 + y * sy).round() as i64,
        (w * sx).round() as i64,
        (h * sy).round() as i64,
    ])
}

fn walk(id: &str, recs: &HashMap<String, AxRec>, ctx: &mut Ctx, depth: usize) -> Vec<AxNode> {
    if depth > MAX_DEPTH || ctx.seen >= MAX_AX_NODES {
        return Vec::new();
    }
    let Some(rec) = recs.get(id) else {
        return Vec::new();
    };
    ctx.seen += 1;
    if rec.ignored {
        return rec
            .children
            .iter()
            .flat_map(|c| walk(c, recs, ctx, depth + 1))
            .collect();
    }
    let snap = rec.backend.and_then(|b| ctx.snap.get(&b));
    let secure =
        prop(&rec.props, "protected").is_some_and(|v| v == "true") || snap.is_some_and(|s| is_secure_input(&s.attrs));
    if secure {
        return Vec::new(); // never listed, its value never read, nothing under it
    }
    let dialog = matches!(rec.role.as_str(), "dialog" | "alertDialog" | "alertdialog" | "alert");
    let mut children = Vec::new();
    for c in &rec.children {
        children.extend(walk(c, recs, ctx, depth + 1));
    }
    let role = match role_for(&rec.role) {
        Some(r) => r,
        None => return children,
    };
    let attrs = snap.map(|s| s.attrs.as_slice()).unwrap_or(&[]);
    let id_attr = clean_text(attr(attrs, "id"), 80);
    let testid = clean_text(attr(attrs, "data-testid"), 80);
    let name = clean_text(&rec.name, MAX_TEXT);
    let description = clean_text(&rec.description, MAX_TEXT);
    let placeholder = clean_text(
        prop(&rec.props, "placeholder").unwrap_or_else(|| attr(attrs, "placeholder")),
        MAX_TEXT,
    );
    let role_text = prop(&rec.props, "roledescription").unwrap_or("");
    let label = if !description.is_empty() {
        description
    } else {
        clean_text(role_text, MAX_TEXT)
    };
    let value = if !rec.value.trim().is_empty() {
        clean_text(&rec.value, MAX_TEXT)
    } else {
        clean_text(prop(&rec.props, "valuetext").unwrap_or(""), MAX_TEXT)
    };
    let disabled = prop(&rec.props, "disabled").is_some_and(|v| v == "true")
        || attrs.iter().any(|(k, _)| k == "disabled")
        || attr(attrs, "aria-disabled").eq_ignore_ascii_case("true");
    let rect = snap.and_then(|s| s.bounds).and_then(|b| to_frame(b, ctx));
    let Some(rect) = rect else {
        return children; // no layout box, or not visible in the viewport
    };
    let loc_role = locator_role(&rec.role);
    let locator = semantic_locator(loc_role, &name, &id_attr, &testid);
    let node = AxNode {
        role: role.to_string(),
        title: (!name.is_empty()).then_some(name),
        label: (!label.is_empty()).then_some(label),
        placeholder: (!placeholder.is_empty()).then_some(placeholder),
        id: (!id_attr.is_empty()).then_some(id_attr),
        value: (!value.is_empty()).then_some(value),
        enabled: !disabled,
        secure: false,
        owner: Some(ctx.binding),
        rect,
        dialog,
        children,
        source: Some("dom"),
        locator,
        backend_id: rec.backend,
    };
    vec![node]
}

/// Map the DevTools accessibility tree, DOM snapshot and viewport metrics of
/// the bound page into normalized nodes (rects in the pixels of `frame`).
/// Returns the nodes and the viewport's frame rectangle when the viewport
/// lies inside the bound window (`window_frame`).
pub fn nodes_from_cdp(
    ax: &Value,
    snapshot: &Value,
    vp: &Viewport,
    region: [f64; 4],
    frame: [u32; 2],
    window_frame: [i64; 4],
    binding: TargetBinding,
) -> Option<(Vec<AxNode>, [i64; 4])> {
    nodes_from_cdp_in(ax, snapshot, vp, region, frame, window_frame, None, binding)
}

/// [`nodes_from_cdp`] with the page viewport's rectangle in the frame when
/// the OS accessibility tree gives it (the page's own `window.screenLeft` can
/// be the outer window, including the browser's border and side panels).
#[allow(clippy::too_many_arguments)]
pub fn nodes_from_cdp_in(
    ax: &Value,
    snapshot: &Value,
    vp: &Viewport,
    region: [f64; 4],
    frame: [u32; 2],
    window_frame: [i64; 4],
    viewport_frame: Option<[i64; 4]>,
    binding: TargetBinding,
) -> Option<(Vec<AxNode>, [i64; 4])> {
    let viewport = viewport_frame.or_else(|| vp.frame_rect(region, frame))?;
    if !rect_inside(viewport, window_frame) {
        return None;
    }
    let snap = parse_snapshot(snapshot)?;
    let recs = parse_ax(ax)?;
    if recs.is_empty() {
        return None;
    }
    let doc = snapshot.get("documents")?.as_array()?.first()?;
    let scroll_x = doc.get("scrollOffsetX").and_then(Value::as_f64).unwrap_or(vp.scroll_x);
    let scroll_y = doc.get("scrollOffsetY").and_then(Value::as_f64).unwrap_or(vp.scroll_y);
    let mut ctx = Ctx {
        snap: &snap,
        vp,
        scroll_x,
        scroll_y,
        viewport_frame: viewport,
        binding,
        seen: 0,
    };
    let mut linked: HashSet<&str> = HashSet::new();
    for r in recs.values() {
        for c in &r.children {
            linked.insert(c.as_str());
        }
    }
    let mut roots: Vec<&String> = recs.keys().filter(|id| !linked.contains(id.as_str())).collect();
    roots.sort();
    let mut out = Vec::new();
    for r in roots {
        out.extend(walk(r, &recs, &mut ctx, 0));
        if ctx.seen >= MAX_AX_NODES {
            break;
        }
    }
    // A page with no element the table can list (a blank page, or a tree this
    // mapping does not know) leaves the UI Automation rows alone.
    (!out.is_empty()).then_some((out, viewport))
}

#[cfg(test)]
mod tests {
    use super::*;

    const APP: TargetBinding = TargetBinding {
        pid: 42,
        start_time: 1000,
    };

    fn vp() -> Viewport {
        Viewport {
            scroll_x: 0.0,
            scroll_y: 0.0,
            width: 800.0,
            height: 600.0,
            dpr: 1.0,
            screen_left: 100.0,
            screen_top: 100.0,
        }
    }

    fn ax_node(id: &str, role: &str, name: &str, backend: i64, children: &[&str]) -> Value {
        json!({ "nodeId": id, "role": {"type": "role", "value": role}, "name": {"type": "computedString", "value": name}, "backendDOMNodeId": backend, "childIds": children })
    }

    #[allow(clippy::type_complexity)]
    fn snapshot(nodes: &[(&str, i64, &[(&str, &str)], Option<[f64; 4]>)]) -> Value {
        let mut names = Vec::new();
        let mut types = Vec::new();
        let mut backends = Vec::new();
        let mut attrs = Vec::new();
        let mut layout_nodes = Vec::new();
        let mut layout_bounds = Vec::new();
        let mut parents = Vec::new();
        for (i, (tag, backend, a, bounds)) in nodes.iter().enumerate() {
            names.push(json!(tag));
            types.push(json!(1));
            backends.push(json!(backend));
            let mut list = Vec::new();
            for (k, v) in *a {
                list.push(json!(k));
                list.push(json!(v));
            }
            attrs.push(Value::Array(list));
            parents.push(json!(if i == 0 { -1 } else { 0 }));
            if let Some(b) = bounds {
                layout_nodes.push(json!(i));
                layout_bounds.push(json!([b[0], b[1], b[2], b[3]]));
            }
        }
        json!({"documents": [{
            "nodes": {"parentIndex": parents, "nodeType": types, "nodeName": names, "backendNodeId": backends, "attributes": attrs},
            "layout": {"nodeIndex": layout_nodes, "bounds": layout_bounds},
            "scrollOffsetX": 0.0, "scrollOffsetY": 0.0
        }]})
    }

    #[test]
    fn only_loopback_devtools_websockets_are_followed() {
        assert_eq!(
            loopback_page_ws("ws://127.0.0.1:9222/devtools/page/AB", 9222).as_deref(),
            Some("/devtools/page/AB")
        );
        assert_eq!(
            loopback_page_ws("ws://localhost:9222/devtools/page/AB", 9222).as_deref(),
            Some("/devtools/page/AB")
        );
        assert_eq!(
            loopback_page_ws("ws://[::1]:9222/devtools/page/AB", 9222).as_deref(),
            Some("/devtools/page/AB")
        );
        assert!(loopback_page_ws("ws://10.0.0.2:9222/devtools/page/AB", 9222).is_none());
        assert!(loopback_page_ws("ws://127.0.0.1:9333/devtools/page/AB", 9222).is_none());
        assert!(loopback_page_ws("ws://127.0.0.1:9222/devtools/browser/AB", 9222).is_none());
        assert!(loopback_page_ws("wss://127.0.0.1:9222/devtools/page/AB", 9222).is_none());
        assert!(loopback_page_ws("ws://example.com:9222/devtools/page/AB", 9222).is_none());
    }

    #[test]
    fn the_bound_page_is_the_active_tab_and_never_a_background_one() {
        let page = |id: &str, title: &str, url: &str| PageTarget {
            id: id.into(),
            title: title.into(),
            url: url.into(),
            ws_path: format!("/devtools/page/{id}"),
        };
        let tabs = vec![
            page("a", "Inbox", "https://mail.example/inbox"),
            page("b", "Report - Q3", "https://docs.example/report"),
            page("c", "Settings", "https://app.example/settings"),
        ];
        assert_eq!(bound_page(&tabs, "Report - Q3 - Google Chrome").unwrap().id, "b");
        assert_eq!(bound_page(&tabs, "Report - Q3 - Vivaldi").unwrap().id, "b");
        assert_eq!(
            bound_page(&tabs, "Report - Q3 - Microsoft\u{200B} Edge").unwrap().id,
            "b"
        );
        assert_eq!(bound_page(&tabs, "Settings — My Electron App").unwrap().id, "c");
        assert_eq!(bound_page(&tabs, "Report - Q3").unwrap().id, "b");
        // No title matches: nothing is attached (a background tab is never read).
        assert!(bound_page(&tabs, "Some Other Window").is_none());
        // Two pages match: ambiguous, refused.
        let twice = vec![
            page("a", "Inbox", "https://a.example/"),
            page("b", "Inbox", "https://b.example/"),
        ];
        assert!(bound_page(&twice, "Inbox - Google Chrome").is_none());
        // An app's only page is its own, whatever the window title.
        assert_eq!(bound_page(&tabs[..1], "My App").unwrap().id, "a");
        assert!(bound_page(&[], "Inbox - Google Chrome").is_none());
    }

    #[test]
    fn the_viewport_must_land_inside_the_bound_window() {
        let v = vp();
        let region = [0.0, 0.0, 1280.0, 800.0];
        let frame = [1280, 800];
        let rect = v.frame_rect(region, frame).unwrap();
        assert_eq!(rect, [100, 100, 800, 600]);
        assert!(rect_inside(rect, [80, 80, 900, 700]));
        assert!(!rect_inside(rect, [150, 100, 800, 600]), "left of the window");
        assert!(!rect_inside(rect, [100, 100, 300, 300]), "wider than the window");
        // A scaled frame maps both rects the same way.
        let scaled = v.frame_rect([0.0, 0.0, 640.0, 400.0], [640, 400]).unwrap();
        assert_eq!(scaled, [100, 100, 800, 600]);
        assert!(v.frame_rect([0.0, 0.0, 0.0, 400.0], frame).is_none());
        // A viewport far from the window refuses the DOM path.
        let other = Viewport {
            screen_left: 2000.0,
            ..v
        };
        let r = other.frame_rect(region, frame).unwrap();
        assert!(!rect_inside(r, [80, 80, 900, 700]));
    }

    #[test]
    fn locators_are_semantic_and_capped() {
        assert_eq!(
            semantic_locator("button", "Send report", "send", "send-btn").as_deref(),
            Some("role=button[name=\"Send report\"]")
        );
        assert_eq!(
            semantic_locator("textbox", "", "search", "").as_deref(),
            Some("#search")
        );
        assert_eq!(
            semantic_locator("", "", "", "submit").as_deref(),
            Some("[data-testid=\"submit\"]")
        );
        assert_eq!(semantic_locator("tab", "", "", "").as_deref(), Some("role=tab"));
        assert_eq!(
            semantic_locator("", "Hello \"world\"", "", "").as_deref(),
            Some("text=\"Hello \\\"world\\\"\"")
        );
        let long = semantic_locator("button", &"x".repeat(500), "", "").unwrap();
        assert_eq!(long.chars().count(), "role=button[name=\"".len() + 60 + "\"]".len());
        assert!(long.chars().count() <= MAX_LOCATOR);
        assert_eq!(semantic_locator("", "", "", ""), None);
    }

    #[test]
    fn password_and_secure_fields_are_never_listed() {
        assert!(is_secure_input(&[("type".into(), "password".into())]));
        assert!(is_secure_input(&[("type".into(), "PASSWORD".into())]));
        assert!(is_secure_input(&[(
            "autocomplete".into(),
            "section-blue cc-number".into()
        )]));
        assert!(is_secure_input(&[("autocomplete".into(), "one-time-code".into())]));
        assert!(!is_secure_input(&[("type".into(), "text".into())]));
        assert!(!is_secure_input(&[("autocomplete".into(), "email".into())]));
    }

    #[test]
    fn dom_nodes_carry_roles_names_aria_shadow_and_locators_and_hide_passwords() {
        let ax = json!({"nodes": [
            ax_node("1", "RootWebArea", "Freefall DOM Fixture", 10, &["2", "4", "7", "8"]),
            ax_node("2", "button", "Send report", 11, &[]),
            ax_node("4", "textField", "Password", 12, &[]),
            ax_node("7", "link", "More details", 13, &[]),
            ax_node("8", "alertDialog", "Delete report?", 14, &["81", "9"]),
            ax_node("81", "StaticText", "This cannot be undone.", 15, &[]),
            ax_node("9", "button", "Delete", 16, &[]),
        ]});
        let snap = snapshot(&[
            ("#document", 10, &[], Some([0.0, 0.0, 800.0, 600.0])),
            (
                "BUTTON",
                11,
                &[("aria-description", "Sends the report to the team")],
                Some([10.0, 20.0, 100.0, 30.0]),
            ),
            (
                "INPUT",
                12,
                &[("type", "password"), ("placeholder", "Password")],
                Some([10.0, 70.0, 200.0, 24.0]),
            ),
            ("A", 13, &[("id", "more-link")], Some([10.0, 110.0, 80.0, 20.0])),
            (
                "DIV",
                14,
                &[("role", "alertdialog")],
                Some([200.0, 100.0, 300.0, 150.0]),
            ),
            ("P", 15, &[], Some([210.0, 120.0, 200.0, 20.0])),
            ("BUTTON", 16, &[], Some([210.0, 180.0, 60.0, 24.0])),
        ]);
        let mut axv = ax;
        // The password's value is in the accessibility answer: never sent.
        axv["nodes"][2]["value"] = json!({"type": "string", "value": "hunter2"});
        axv["nodes"][1]["description"] = json!({"type": "string", "value": "Sends the report to the team"});
        let (nodes, view) = nodes_from_cdp(
            &axv,
            &snap,
            &vp(),
            [0.0, 0.0, 1280.0, 800.0],
            [1280, 800],
            [0, 0, 1280, 800],
            APP,
        )
        .unwrap();
        assert_eq!(view, [100, 100, 800, 600]);
        let (table, _) = crate::privacy::element_table(&nodes, APP, [1280, 800]);
        let find = |name: &str| table.iter().find(|e| e.title.as_deref() == Some(name)).cloned();
        let send = find("Send report").unwrap();
        assert_eq!(send.role, "button");
        assert_eq!(send.label.as_deref(), Some("Sends the report to the team"));
        assert_eq!(send.source.as_deref(), Some("dom"));
        assert_eq!(send.locator.as_deref(), Some("role=button[name=\"Send report\"]"));
        assert_eq!((send.x, send.y, send.w, send.h), (110, 120, 100, 30));
        let link = find("More details").unwrap();
        assert_eq!(link.locator.as_deref(), Some("role=link[name=\"More details\"]"));
        // The password field and its value are gone (not listed, not in any field).
        assert!(find("Password").is_none());
        assert!(!format!("{table:?}").contains("hunter2"));
        // The dialog's title and text are on the button under it.
        let delete = find("Delete").unwrap();
        assert_eq!(delete.dialog.as_deref(), Some("Delete report? This cannot be undone."));
        assert_eq!(delete.source.as_deref(), Some("dom"));
        // Shadow DOM content is an ordinary node in the tree (a button in a
        // shadow root, with the locator of its accessible name).
        let shadow_button = json!([
            ax_node("s1", "RootWebArea", "Host", 20, &["s2"]),
            ax_node("s2", "button", "Inside shadow", 21, &[]),
        ]);
        let snap2 = snapshot(&[
            ("#document", 20, &[], Some([0.0, 0.0, 800.0, 600.0])),
            ("BUTTON", 21, &[("id", "shadow-button")], Some([20.0, 20.0, 90.0, 28.0])),
        ]);
        let (rows, _) = nodes_from_cdp(
            &json!({"nodes": shadow_button}),
            &snap2,
            &vp(),
            [0.0, 0.0, 1280.0, 800.0],
            [1280, 800],
            [0, 0, 1280, 800],
            APP,
        )
        .unwrap();
        let (t2, _) = crate::privacy::element_table(&rows, APP, [1280, 800]);
        let b = t2.iter().find(|e| e.title.as_deref() == Some("Inside shadow")).unwrap();
        assert_eq!(b.locator.as_deref(), Some("role=button[name=\"Inside shadow\"]"));
        // A page outside the bound window is refused.
        assert!(
            nodes_from_cdp(
                &axv,
                &snap,
                &vp(),
                [0.0, 0.0, 1280.0, 800.0],
                [1280, 800],
                [0, 0, 50, 50],
                APP
            )
            .is_none()
        );
        // An element scrolled out of the viewport is not listed.
        let scrolled = Viewport {
            scroll_y: 400.0,
            ..vp()
        };
        let ax_small = json!({"nodes": [
            ax_node("1", "RootWebArea", "Page", 10, &["2"]),
            ax_node("2", "button", "Top", 11, &[]),
        ]});
        let snap_small = snapshot(&[
            ("#document", 10, &[], Some([0.0, 0.0, 800.0, 1600.0])),
            ("BUTTON", 11, &[], Some([10.0, 20.0, 100.0, 30.0])),
        ]);
        let mut s2v = snap_small;
        s2v["documents"][0]["scrollOffsetY"] = json!(400.0);
        let (rows, _) = nodes_from_cdp(
            &ax_small,
            &s2v,
            &scrolled,
            [0.0, 0.0, 1280.0, 800.0],
            [1280, 800],
            [0, 0, 1280, 800],
            APP,
        )
        .unwrap();
        let names: Vec<_> = rows.iter().flat_map(collect).map(|n| n.title.clone()).collect();
        assert!(!names.contains(&Some("Top".to_string())), "scrolled off: {names:?}");
    }

    #[test]
    fn snapshot_attributes_are_read_through_the_string_table() {
        // Chrome DevTools Protocol puts attribute names and values in the
        // snapshot's string table; the old fake snapshots used plain strings.
        let mut snap = snapshot(&[
            ("#document", 10, &[], Some([0.0, 0.0, 800.0, 600.0])),
            ("INPUT", 11, &[], Some([10.0, 20.0, 200.0, 24.0])),
            ("INPUT", 12, &[], Some([10.0, 50.0, 200.0, 24.0])),
        ]);
        snap["strings"] = json!(["placeholder", "Search items", "type", "password"]);
        snap["documents"][0]["nodes"]["attributes"] = json!([[], [0, 1], [2, 3]]);
        let ax = json!({"nodes": [
            ax_node("1", "RootWebArea", "Page", 10, &["2", "3"]),
            ax_node("2", "textField", "Search", 11, &[]),
            ax_node("3", "textField", "Secret", 12, &[]),
        ]});
        let (rows, _) = nodes_from_cdp(
            &ax,
            &snap,
            &vp(),
            [0.0, 0.0, 1280.0, 800.0],
            [1280, 800],
            [0, 0, 1280, 800],
            APP,
        )
        .unwrap();
        let all: Vec<_> = rows.iter().flat_map(collect).collect();
        let search = all.iter().find(|n| n.title.as_deref() == Some("Search")).unwrap();
        assert_eq!(search.placeholder.as_deref(), Some("Search items"));
        // The password field is identified through its resolved `type`
        // attribute and dropped, with its value, before the table.
        assert!(all.iter().all(|n| n.title.as_deref() != Some("Secret")));
    }

    #[test]
    fn an_explicit_page_viewport_maps_css_rects_into_the_frame() {
        let ax = json!({"nodes": [
            ax_node("1", "RootWebArea", "Page", 10, &["2"]),
            ax_node("2", "button", "Send", 11, &[]),
        ]});
        let snap = snapshot(&[
            ("#document", 10, &[], Some([0.0, 0.0, 1037.0, 674.0])),
            ("BUTTON", 11, &[], Some([10.0, 20.0, 100.0, 30.0])),
        ]);
        let vp = Viewport {
            width: 1037.0,
            height: 674.0,
            dpr: 1.0,
            screen_left: 60.0,
            screen_top: 60.0,
            ..vp()
        };
        let region = [0.0, 0.0, 1920.0, 1080.0];
        let frame = [1086, 793];
        let window_frame = [38, 44, 614, 582];
        // The page's own screenLeft is the outer window: its viewport frame
        // starts left of the window's extended bounds and is refused.
        assert!(nodes_from_cdp(&ax, &snap, &vp, region, frame, window_frame, APP).is_none());
        // The UIA document rectangle is the real viewport: CSS rects map from
        // it, and it is returned as the viewport.
        let viewport = [62, 105, 587, 495];
        let (rows, view) =
            nodes_from_cdp_in(&ax, &snap, &vp, region, frame, window_frame, Some(viewport), APP).unwrap();
        assert_eq!(view, viewport);
        let send = rows
            .iter()
            .flat_map(collect)
            .find(|n| n.title.as_deref() == Some("Send"))
            .unwrap();
        assert_eq!(send.rect, [68, 120, 57, 22]);
    }

    fn collect(n: &AxNode) -> Vec<AxNode> {
        let mut out = vec![n.clone()];
        for c in &n.children {
            out.extend(collect(c));
        }
        out
    }

    // --------------------------------------------------- fake devtools server

    fn read_request(stream: &mut TcpStream) -> String {
        let mut buf = Vec::new();
        let mut b = [0u8; 512];
        loop {
            let n = stream.read(&mut b).unwrap_or(0);
            if n == 0 {
                break;
            }
            buf.extend_from_slice(&b[..n]);
            if buf.windows(4).any(|w| w == b"\r\n\r\n") {
                break;
            }
        }
        String::from_utf8_lossy(&buf).into_owned()
    }

    fn answer(stream: &mut TcpStream, body: &str) {
        let r = format!(
            "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
            body.len()
        );
        let _ = stream.write_all(r.as_bytes());
    }

    #[test]
    fn devtools_http_and_the_page_socket_are_read_over_loopback() {
        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        let ax = json!({"nodes": [
            ax_node("1", "RootWebArea", "Fixture", 10, &["2"]),
            ax_node("2", "button", "Press me", 11, &[]),
        ]});
        let snap = snapshot(&[
            ("#document", 10, &[], Some([0.0, 0.0, 800.0, 600.0])),
            ("BUTTON", 11, &[], Some([10.0, 20.0, 90.0, 28.0])),
        ]);
        let server = std::thread::spawn(move || {
            let (mut s, _) = listener.accept().unwrap();
            let req = read_request(&mut s);
            assert!(req.starts_with("GET /json/version HTTP/1.1"), "{req}");
            answer(&mut s, &json!({"Browser": "Chrome/156.0.0.0", "Protocol-Version": "1.3", "webSocketDebuggerUrl": format!("ws://127.0.0.1:{port}/devtools/browser/x")}).to_string());
            drop(s);
            let (mut s, _) = listener.accept().unwrap();
            let req = read_request(&mut s);
            assert!(req.starts_with("GET /json/list HTTP/1.1"), "{req}");
            let list = json!([
                {"id": "p0", "type": "background_page", "title": "ext", "url": "chrome-extension://x/y", "webSocketDebuggerUrl": format!("ws://127.0.0.1:{port}/devtools/page/p0")},
                {"id": "p1", "type": "page", "title": "Fixture", "url": "http://127.0.0.1:1/", "webSocketDebuggerUrl": format!("ws://127.0.0.1:{port}/devtools/page/p1")},
                {"id": "p2", "type": "page", "title": "Other", "url": "http://127.0.0.1:1/other", "webSocketDebuggerUrl": format!("ws://10.0.0.9:{port}/devtools/page/p2")},
            ]);
            answer(&mut s, &list.to_string());
            drop(s);
            let (s, _) = listener.accept().unwrap();
            let mut ws = tungstenite::accept(s).unwrap();
            loop {
                let Ok(msg) = ws.read() else { break };
                let Message::Text(t) = msg else { continue };
                let v: Value = serde_json::from_str(t.as_str()).unwrap();
                let id = v["id"].as_u64().unwrap();
                let method = v["method"].as_str().unwrap();
                let result = match method {
                    "Accessibility.enable" | "DOM.enable" => json!({}),
                    "Runtime.evaluate" => {
                        json!({"result": {"type": "object", "value": {"scrollX": 0, "scrollY": 0, "innerWidth": 800, "innerHeight": 600, "devicePixelRatio": 1, "screenLeft": 100, "screenTop": 100}}})
                    }
                    "DOMSnapshot.captureSnapshot" => {
                        let mut s = snap.clone();
                        s["documents"][0]["scrollOffsetX"] = json!(0.0);
                        s["documents"][0]["scrollOffsetY"] = json!(0.0);
                        s
                    }
                    "Accessibility.getFullAXTree" => ax.clone(),
                    _ => json!({}),
                };
                ws.send(Message::text(json!({"id": id, "result": result}).to_string()))
                    .unwrap();
            }
        });
        let version = devtools_version(port, Duration::from_secs(2)).unwrap();
        assert!(version["Browser"].as_str().unwrap().contains("Chrome"));
        let pages = page_targets(port, Duration::from_secs(2)).unwrap();
        assert_eq!(pages.len(), 1, "browser-internal pages and other hosts are left out");
        assert_eq!(pages[0].title, "Fixture");
        let page = bound_page(&pages, "Fixture - Google Chrome").unwrap();
        let mut cdp = Cdp::connect(port, &page.ws_path, Duration::from_secs(2)).unwrap();
        let (nodes, view, seen_vp) = read_page(
            &mut cdp,
            Duration::from_secs(2),
            [0.0, 0.0, 1280.0, 800.0],
            [1280, 800],
            [0, 0, 1280, 800],
            APP,
        )
        .unwrap();
        assert_eq!(view, [100, 100, 800, 600]);
        assert_eq!((seen_vp.width, seen_vp.height, seen_vp.dpr), (800.0, 600.0, 1.0));
        let (table, _) = crate::privacy::element_table(&nodes, APP, [1280, 800]);
        let b = table.iter().find(|e| e.title.as_deref() == Some("Press me")).unwrap();
        assert_eq!(b.locator.as_deref(), Some("role=button[name=\"Press me\"]"));
        assert_eq!((b.x, b.y), (110, 120));
        drop(cdp);
        server.join().unwrap();
    }
}
