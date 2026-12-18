//! Wayland backends over xdg-desktop-portal (Linux only): ScreenCast capture
//! (frames from PipeWire), RemoteDesktop input for drive mode, and the
//! GlobalShortcuts stop shortcut.
//!
//! Never run on real Linux by its author: cross-checked from macOS. Needs a
//! portal backend (GNOME, KDE, wlroots, Hyprland) and, for frames, the
//! `pipewire` feature.

use std::cell::Cell;
use std::collections::HashMap;
use std::rc::Rc;
use std::sync::mpsc::Sender;
use std::time::Duration;

use freefall_client_core::backend::{Capture, Frame, Input};
use freefall_client_core::plan::PlannedEvent;
use freefall_client_core::privacy::{CapturePlan, TargetBinding, WindowInfo};
use freefall_client_core::protocol::{DisplayInfo, Mode};
use zbus::blocking::Connection;
use zbus::proxy::CacheProperties;
use zbus::zvariant::{ObjectPath, OwnedFd, OwnedObjectPath, OwnedValue, Value};

use crate::input::{self, Op};
use crate::keysyms;
use crate::monitor;
use crate::pixels::{self, Canvas, PixelFormat};
use crate::portal::{self, DESTINATION, OBJECT, PrivateStream, Stream};

fn e<E: std::fmt::Display>(err: E) -> String {
    format!("portal: {err}")
}

type Options<'a> = HashMap<&'a str, Value<'a>>;

/// One portal session on the session bus (closed when dropped).
pub struct Portal {
    conn: Connection,
    tokens: u32,
}

/// A portal method call itself (not the user's answer) must not hang.
const CALL_TIMEOUT: Duration = Duration::from_secs(10);
/// How long a Response may take: the user may be looking at a picker.
const RESPONSE_TIMEOUT: Duration = Duration::from_secs(120);

impl Portal {
    pub fn connect() -> Result<Portal, String> {
        let conn = zbus::blocking::connection::Builder::session()
            .map_err(e)?
            .method_timeout(CALL_TIMEOUT)
            .build()
            .map_err(e)?;
        Ok(Portal { conn, tokens: 0 })
    }

    fn token(&mut self) -> String {
        self.tokens += 1;
        format!("freefall_{}_{}", std::process::id(), self.tokens)
    }

    /// Call a portal method that answers through a Request object, and wait
    /// for its Response (the user may be looking at a dialog).
    fn request<B>(
        &self,
        iface: &str,
        method: &str,
        token: &str,
        body: &B,
    ) -> Result<HashMap<String, OwnedValue>, String>
    where
        B: serde::Serialize + zbus::zvariant::DynamicType,
    {
        let unique = self
            .conn
            .unique_name()
            .ok_or("no unique name on the session bus")?
            .to_string();
        let path = portal::request_path(&unique, token);
        let proxy = zbus::blocking::proxy::Builder::<zbus::blocking::Proxy>::new(&self.conn)
            .destination(DESTINATION)
            .map_err(e)?
            .path(path)
            .map_err(e)?
            .interface("org.freedesktop.portal.Request")
            .map_err(e)?
            .cache_properties(CacheProperties::No)
            .build()
            .map_err(e)?;
        // Subscribe before the call so the Response can not be missed; wait
        // for it on a helper thread so a portal that never answers times out.
        let mut responses = proxy.receive_signal("Response").map_err(e)?;
        let (answer, answered) = std::sync::mpsc::channel();
        std::thread::Builder::new()
            .name("freefall-portal-response".into())
            .spawn(move || {
                let _ = answer.send(responses.next());
            })
            .map_err(|err| format!("portal thread: {err}"))?;
        self.conn
            .call_method(Some(DESTINATION), OBJECT, Some(iface), method, body)
            .map_err(e)?;
        let msg = match answered.recv_timeout(RESPONSE_TIMEOUT) {
            Ok(Some(msg)) => msg,
            Ok(None) => return Err("the portal went away".into()),
            Err(_) => {
                return Err(format!(
                    "the portal did not answer {method} within {} s",
                    RESPONSE_TIMEOUT.as_secs()
                ));
            }
        };
        let (code, results): (u32, HashMap<String, OwnedValue>) = msg.body().deserialize().map_err(e)?;
        portal::response(code)?;
        Ok(results)
    }

    fn session_handle(results: &HashMap<String, OwnedValue>) -> Result<OwnedObjectPath, String> {
        let v = results.get("session_handle").ok_or("no session handle")?;
        let s: String = match &**v {
            Value::Str(s) => s.to_string(),
            Value::ObjectPath(p) => p.to_string(),
            _ => return Err("bad session handle".into()),
        };
        OwnedObjectPath::try_from(s).map_err(e)
    }

    fn create_session(&mut self, iface: &str) -> Result<OwnedObjectPath, String> {
        let token = self.token();
        let session_token = self.token();
        let mut o = Options::new();
        o.insert("handle_token", Value::from(token.as_str()));
        o.insert("session_handle_token", Value::from(session_token.as_str()));
        let r = self.request(iface, "CreateSession", &token, &(o,))?;
        Self::session_handle(&r)
    }

    /// Start a screencast (and, for drive mode, remote input in the same
    /// session). Shows the compositor's picker.
    pub fn start(mut self, private: bool, remote: bool) -> Result<PortalSession, String> {
        const SC: &str = "org.freedesktop.portal.ScreenCast";
        const RD: &str = "org.freedesktop.portal.RemoteDesktop";
        let session = self.create_session(if remote { RD } else { SC })?;
        let handle = ObjectPath::from(&session);
        if remote {
            let token = self.token();
            let mut o = Options::new();
            o.insert("handle_token", Value::from(token.as_str()));
            o.insert("types", Value::from(portal::DEVICE_KEYBOARD | portal::DEVICE_POINTER));
            self.request(RD, "SelectDevices", &token, &(&handle, o))?;
        }
        let token = self.token();
        let mut o = Options::new();
        o.insert("handle_token", Value::from(token.as_str()));
        o.insert("types", Value::from(portal::source_type(private)));
        o.insert("multiple", Value::from(false));
        o.insert("cursor_mode", Value::from(portal::CURSOR_EMBEDDED));
        if self.request(SC, "SelectSources", &token, &(&handle, o)).is_err() {
            // Some backends do not offer an embedded cursor: ask without it.
            let token = self.token();
            let mut o = Options::new();
            o.insert("handle_token", Value::from(token.as_str()));
            o.insert("types", Value::from(portal::source_type(private)));
            o.insert("multiple", Value::from(false));
            self.request(SC, "SelectSources", &token, &(&handle, o))?;
        }
        let token = self.token();
        let mut o = Options::new();
        o.insert("handle_token", Value::from(token.as_str()));
        let results = self.request(if remote { RD } else { SC }, "Start", &token, &(&handle, "", o))?;
        let streams = results.get("streams").map(|v| parse_streams(v)).unwrap_or_default();
        let stream = streams.into_iter().next().ok_or("the portal started no stream")?;
        if private && stream.source_type.is_some_and(|t| t != portal::SOURCE_WINDOW) {
            return Err("Private mode needs a window, and a whole screen was picked".into());
        }
        let fd: OwnedFd = self
            .conn
            .call_method(
                Some(DESTINATION),
                OBJECT,
                Some(SC),
                "OpenPipeWireRemote",
                &(&handle, Options::new()),
            )
            .map_err(e)?
            .body()
            .deserialize()
            .map_err(e)?;
        Ok(PortalSession {
            conn: self.conn,
            handle: session,
            stream,
            fd: Some(fd),
        })
    }
}

fn parse_streams(v: &Value) -> Vec<Stream> {
    let v = if let Value::Value(inner) = v { &**inner } else { v };
    let Value::Array(items) = v else { return Vec::new() };
    let mut out = Vec::new();
    for item in items.iter() {
        let item = if let Value::Value(inner) = item { &**inner } else { item };
        let Value::Structure(s) = item else { continue };
        let (Some(Value::U32(node)), Some(Value::Dict(props))) = (s.fields().first(), s.fields().get(1)) else {
            continue;
        };
        let mut stream = Stream {
            node: *node,
            ..Default::default()
        };
        for (k, val) in props.iter() {
            let val = if let Value::Value(inner) = val { &**inner } else { val };
            let pair = |v: &Value| match v {
                Value::Structure(p) => match p.fields() {
                    [Value::I32(a), Value::I32(b)] => Some([*a, *b]),
                    _ => None,
                },
                _ => None,
            };
            match (k, val) {
                (Value::Str(k), v) if k.as_str() == "position" => stream.position = pair(v),
                (Value::Str(k), v) if k.as_str() == "size" => stream.size = pair(v),
                (Value::Str(k), Value::U32(t)) if k.as_str() == "source_type" => stream.source_type = Some(*t),
                (Value::Str(k), Value::U64(n)) if k.as_str() == "pipewire-serial" => stream.serial = Some(*n),
                _ => {}
            }
        }
        out.push(stream);
    }
    out
}

/// BindShortcuts results: `shortcuts` is `a(sa{sv})`; each id with its
/// `trigger_description` (empty when the compositor gives none).
fn parse_shortcuts(v: &Value) -> Vec<(String, String)> {
    let v = if let Value::Value(inner) = v { &**inner } else { v };
    let Value::Array(items) = v else { return Vec::new() };
    let mut out = Vec::new();
    for item in items.iter() {
        let item = if let Value::Value(inner) = item { &**inner } else { item };
        let Value::Structure(s) = item else { continue };
        let (Some(Value::Str(id)), Some(Value::Dict(props))) = (s.fields().first(), s.fields().get(1)) else {
            continue;
        };
        let mut trigger = String::new();
        for (k, val) in props.iter() {
            let val = if let Value::Value(inner) = val { &**inner } else { val };
            if let (Value::Str(k), Value::Str(t)) = (k, val)
                && k.as_str() == "trigger_description"
            {
                trigger = t.to_string();
            }
        }
        out.push((id.to_string(), trigger));
    }
    out
}

/// A started screencast (and remote desktop) session.
pub struct PortalSession {
    conn: Connection,
    handle: OwnedObjectPath,
    pub stream: Stream,
    /// The PipeWire remote; taken by the frame source.
    pub fd: Option<OwnedFd>,
}

impl PortalSession {
    fn notify<B>(&self, method: &str, body: &B) -> Result<(), String>
    where
        B: serde::Serialize + zbus::zvariant::DynamicType,
    {
        self.conn
            .call_method(
                Some(DESTINATION),
                OBJECT,
                Some("org.freedesktop.portal.RemoteDesktop"),
                method,
                body,
            )
            .map(|_| ())
            .map_err(e)
    }
}

impl Drop for PortalSession {
    fn drop(&mut self) {
        let _ = self.conn.call_method(
            Some(DESTINATION),
            &self.handle,
            Some("org.freedesktop.portal.Session"),
            "Close",
            &(),
        );
    }
}

// ------------------------------------------------------------------ monitors

/// One mode of a monitor in Mutter's DisplayConfig state: id, width,
/// height, refresh rate, preferred scale, supported scales, properties.
type MutterMode = (String, i32, i32, f64, f64, Vec<f64>, HashMap<String, OwnedValue>);
/// Connector, vendor, product, serial.
type MutterSpec = (String, String, String, String);
type MutterMonitor = (MutterSpec, Vec<MutterMode>, HashMap<String, OwnedValue>);
/// x, y, scale, transform, primary, monitors, properties.
type MutterLogical = (i32, i32, f64, u32, bool, Vec<MutterSpec>, HashMap<String, OwnedValue>);
type MutterState = (u32, Vec<MutterMonitor>, Vec<MutterLogical>, HashMap<String, OwnedValue>);

/// The monitors' sizes in logical points from Mutter's DisplayConfig on
/// the session bus (GNOME, where XWayland may not run).
pub fn mutter_monitor_sizes() -> Result<Vec<[i32; 2]>, String> {
    let conn = Connection::session().map_err(e)?;
    let reply = conn
        .call_method(
            Some("org.gnome.Mutter.DisplayConfig"),
            "/org/gnome/Mutter/DisplayConfig",
            Some("org.gnome.Mutter.DisplayConfig"),
            "GetCurrentState",
            &(),
        )
        .map_err(e)?;
    let (_serial, monitors, logical, props): MutterState = reply.body().deserialize().map_err(e)?;
    let physical = props.get("layout-mode").and_then(|v| v.downcast_ref::<u32>().ok()) == Some(2);
    let current = |m: &MutterMonitor| {
        m.1.iter()
            .find(|mode| mode.6.get("is-current").and_then(|v| v.downcast_ref::<bool>().ok()) == Some(true))
            .map(|mode| [mode.1, mode.2])
    };
    let sizes: Vec<[i32; 2]> = logical
        .iter()
        .filter_map(|(_, _, scale, transform, _, specs, _)| {
            let spec = specs.first()?;
            let mode = monitors.iter().find(|m| &m.0 == spec).and_then(current)?;
            Some(portal::logical_size(mode, *scale, *transform, physical))
        })
        .collect();
    if sizes.is_empty() {
        return Err("Mutter lists no monitor".into());
    }
    Ok(sizes)
}

// ------------------------------------------------------------------ frames

/// The newest frame PipeWire delivered.
#[derive(Debug, Clone)]
pub struct RawFrame {
    pub width: u32,
    pub height: u32,
    /// The buffer the frame was cut from (the producer's video crop); the
    /// frame's own size when nothing was cut.
    pub buffer: [u32; 2],
    pub stride: usize,
    pub format: PixelFormat,
    pub data: Vec<u8>,
}

/// The size of a frame in pixels and of the buffer it was cut from.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct FrameSize {
    pub pixels: [u32; 2],
    pub buffer: [u32; 2],
}

impl FrameSize {
    pub fn of(f: &RawFrame) -> FrameSize {
        FrameSize {
            pixels: [f.width, f.height],
            buffer: f.buffer,
        }
    }
}

pub trait FrameSource {
    fn latest(&self) -> Option<RawFrame>;

    /// The latest frame's size. Sources that can should give it without
    /// copying the pixels.
    fn size(&self) -> Option<FrameSize> {
        self.latest().as_ref().map(FrameSize::of)
    }
}

/// Capture over a portal stream.
pub struct PortalCapture {
    /// Keeps the portal session open (none in tests).
    _session: Option<Rc<PortalSession>>,
    stream: Stream,
    frames: Box<dyn FrameSource>,
    /// Private mode: the target and the check the picked window must pass.
    private: Option<PrivateStream>,
    /// Pixels per logical point, fixed by the first frame seen
    /// ([`portal::stream_scale`]).
    scale: Cell<Option<f64>>,
}

impl PortalCapture {
    /// In Private mode the first frame (`frame_source` waited for it) must
    /// pass the window check before it is used, or the capture is refused.
    pub fn new(
        session: Rc<PortalSession>,
        frames: Box<dyn FrameSource>,
        private: Option<PrivateStream>,
    ) -> Result<Self, String> {
        let stream = session.stream.clone();
        Self::with_stream(Some(session), stream, frames, private)
    }

    fn with_stream(
        session: Option<Rc<PortalSession>>,
        stream: Stream,
        frames: Box<dyn FrameSource>,
        private: Option<PrivateStream>,
    ) -> Result<Self, String> {
        let mut capture = PortalCapture {
            _session: session,
            stream,
            frames,
            private,
            scale: Cell::new(None),
        };
        if capture.private.is_some() {
            let first = capture.frames.size().ok_or("no frame from the compositor yet")?;
            capture.verify(first)?;
        }
        Ok(capture)
    }

    /// Private mode: a frame of `size` must pass the window check (in
    /// logical points, as AT-SPI gives window sizes) before it is used.
    fn verify(&mut self, size: FrameSize) -> Result<(), String> {
        let k = self.scale(size);
        let pt = |px: u32| (f64::from(px) / k).round() as u32;
        let points = [pt(size.pixels[0]), pt(size.pixels[1])];
        match self.private.as_mut() {
            Some(p) => p.verify(points),
            None => Ok(()),
        }
    }

    fn target(&self) -> Option<TargetBinding> {
        self.private.as_ref().map(|p| p.target)
    }

    fn scale(&self, size: FrameSize) -> f64 {
        if let Some(k) = self.scale.get() {
            return k;
        }
        let k = portal::stream_scale(self.stream.size, size.buffer);
        self.scale.set(Some(k));
        k
    }

    /// The stream as a frame of `size` shows it. A window stream is as large
    /// as its (cropped) frames, in logical points: GNOME's size is that of
    /// the monitor-sized buffer the window is cut from, and a HiDPI frame has
    /// more pixels than the window has points.
    fn stream(&self, size: Option<FrameSize>) -> Stream {
        let mut s = self.stream.clone();
        if s.source_type == Some(portal::SOURCE_WINDOW)
            && let Some(f) = size
        {
            let k = self.scale(f);
            let pt = |px: u32| (f64::from(px) / k).round() as i32;
            s.size = Some([pt(f.pixels[0]), pt(f.pixels[1])]);
        }
        s
    }

    /// `[x, y, w, h]` in logical points for a frame of `size`.
    fn bounds(&self, size: Option<FrameSize>) -> Option<[f64; 4]> {
        let b = self.stream(size).bounds(size.map(|f| f.pixels))?;
        // A window stream is its own display: origin at 0,0.
        Some(if self.private.is_some() {
            [0.0, 0.0, b[2], b[3]]
        } else {
            b
        })
    }
}

impl Capture for PortalCapture {
    fn displays(&self) -> Vec<DisplayInfo> {
        let size = self.frames.size();
        let Some(b) = self.bounds(size) else { return Vec::new() };
        let scale = size.map(|f| f64::from(f.pixels[0]) / b[2]).unwrap_or(1.0);
        vec![DisplayInfo {
            id: 1,
            width_pt: b[2],
            height_pt: b[3],
            scale,
            origin: [b[0], b[1]],
        }]
    }

    fn display_bounds(&self, display: u32) -> Option<[f64; 4]> {
        (display == 1).then(|| self.bounds(self.frames.size())).flatten()
    }

    fn windows(&self) -> Vec<WindowInfo> {
        match &self.private {
            Some(p) if p.trusted() => {
                let size = self.frames.size();
                portal::private_window(&self.stream(size), p.target, size.map(|f| f.pixels))
            }
            _ => Vec::new(),
        }
    }

    fn grab(&mut self, _display: u32, plan: &CapturePlan) -> Result<Frame, String> {
        let f = self.frames.latest().ok_or("no frame from the compositor yet")?;
        // Private mode: this frame is the target's window, or nothing is
        // sent. The bounds come from this same verified frame.
        let size = FrameSize::of(&f);
        self.verify(size)?;
        let bounds = self.bounds(Some(size)).ok_or("unknown stream size")?;
        let rgb = pixels::to_rgb(&f.data, f.width, f.height, f.stride, f.format)?;
        let full = Canvas {
            width: f.width,
            height: f.height,
            rgb,
        };
        // The plan's region in buffer pixels (HiDPI buffers are larger than points).
        let region = [
            plan.region[0] - bounds[0],
            plan.region[1] - bounds[1],
            plan.region[2],
            plan.region[3],
        ];
        let r = pixels::to_canvas(region, [0.0, 0.0, bounds[2], bounds[3]], [f.width, f.height]);
        let mut canvas = Canvas::black(r[2].max(1) as u32, r[3].max(1) as u32);
        canvas.paste(&full.rgb, full.width, full.height, -r[0], -r[1], [0, 0, r[2], r[3]]);
        let owner = match (plan.keep.is_some(), self.target()) {
            (false, _) => None,
            // The compositor streams only the picked window.
            (true, Some(t)) if self.stream.source_type == Some(portal::SOURCE_WINDOW) => Some(t),
            (true, _) => return Err("Private mode without a window stream".into()),
        };
        let canvas = canvas.fit_width(pixels::frame_width());
        Ok(Frame {
            jpeg: canvas.jpeg(pixels::JPEG_QUALITY)?,
            width: canvas.width,
            height: canvas.height,
            owner,
        })
    }
}

// ------------------------------------------------------------------ drive-mode input

/// RemoteDesktop portal input for drive mode (the user allowed it in the
/// compositor's dialog).
pub struct RemoteInput {
    session: Rc<PortalSession>,
    hold: input::Hold,
}

impl RemoteInput {
    pub fn new(session: Rc<PortalSession>) -> Self {
        RemoteInput {
            session,
            hold: input::Hold::default(),
        }
    }

    /// Event coordinates for a window stream start at 0,0 (the capture's own
    /// display). A monitor stream keeps the compositor position.
    fn event_bounds(stream: &Stream) -> Option<[f64; 4]> {
        let bounds = stream.bounds(None)?;
        Some(if stream.source_type == Some(portal::SOURCE_WINDOW) {
            [0.0, 0.0, bounds[2], bounds[3]]
        } else {
            bounds
        })
    }
}

impl Input for RemoteInput {
    fn name(&self) -> &'static str {
        "portal-remote-desktop"
    }

    fn post(
        &mut self,
        events: &[PlannedEvent],
        mode: Mode,
        target: Option<TargetBinding>,
    ) -> Result<&'static str, String> {
        if mode != Mode::Drive {
            return input::ElementsOnly.post(events, mode, target);
        }
        let ops = input::ops(events)?;
        if target.is_some() {
            let bounds = Self::event_bounds(&self.session.stream).ok_or("off_target_window")?;
            let keys_on_target = self.session.stream.source_type == Some(portal::SOURCE_WINDOW);
            input::guard_private(
                events,
                (f64::NAN, f64::NAN),
                &|x, y| input::contains(bounds, x, y),
                keys_on_target,
            )?;
        }
        for op in ops {
            if let Err(err) = self.send(&op) {
                let _ = self.release_all();
                return Err(err);
            }
        }
        Ok("hid-events")
    }

    fn held(&self) -> Vec<String> {
        self.hold.names()
    }

    fn release_all(&mut self) -> Result<Vec<String>, String> {
        let names = self.hold.names();
        let ups = self.hold.release_ops();
        self.hold.clear();
        let mut failed: Option<String> = None;
        for op in ups {
            if let Err(err) = self.send(&op)
                && failed.is_none()
            {
                failed = Some(err);
            }
        }
        match failed {
            Some(err) => Err(err),
            None => Ok(names),
        }
    }
}

impl RemoteInput {
    fn send(&mut self, op: &Op) -> Result<(), String> {
        let s = &self.session;
        let handle = ObjectPath::from(&s.handle);
        let origin = s.stream.position.unwrap_or([0, 0]);
        match *op {
            Op::Motion { x, y } => s.notify(
                "NotifyPointerMotionAbsolute",
                &(
                    &handle,
                    Options::new(),
                    s.stream.node,
                    x - origin[0] as f64,
                    y - origin[1] as f64,
                ),
            )?,
            Op::Button { button, press } => {
                s.notify(
                    "NotifyPointerButton",
                    &(&handle, Options::new(), keysyms::evdev_button(button), press as u32),
                )?;
                self.hold.note_button(button, press);
            }
            Op::Scroll { x_button, count } => {
                let axis: u32 = if x_button >= 6 { 1 } else { 0 };
                let steps = if x_button == 4 || x_button == 6 {
                    -(count as i32)
                } else {
                    count as i32
                };
                s.notify("NotifyPointerAxisDiscrete", &(&handle, Options::new(), axis, steps))?;
            }
            Op::Key { keysym, press } => {
                s.notify(
                    "NotifyKeyboardKeysym",
                    &(&handle, Options::new(), keysym as i32, press as u32),
                )?;
                self.hold.note_key(keysym, press);
            }
            Op::Sleep { ms } => std::thread::sleep(std::time::Duration::from_millis(ms)),
        }
        Ok(())
    }
}

// ------------------------------------------------------------------ stop shortcut

/// Bind the stop shortcut through the GlobalShortcuts portal and report its
/// activations from a thread. Fails when the portal backend lacks it.
pub fn start_shortcut_monitor(tx: Sender<monitor::Signal>) -> Result<(), String> {
    const GS: &str = "org.freedesktop.portal.GlobalShortcuts";
    let mut p = Portal::connect()?;
    // An unsandboxed client must name an app id on the bus before it can bind
    // GlobalShortcuts; GNOME refuses with "An app id is required" (public
    // #906). Registering must be the connection's first portal call, and it
    // is best-effort: older portals have no Registry (monitor::bind_error).
    let app_id = monitor::app_id(std::env::var("FREEFALL_APP_ID").ok());
    let registered = p
        .conn
        .call_method(
            Some(DESTINATION),
            OBJECT,
            Some("org.freedesktop.host.portal.Registry"),
            "Register",
            &(app_id.as_str(), Options::new()),
        )
        .map(|_| ())
        .map_err(e);
    let session = p.create_session(GS)?;
    let token = p.token();
    let mut o = Options::new();
    o.insert("handle_token", Value::from(token.as_str()));
    let mut props: HashMap<&str, Value> = HashMap::new();
    props.insert("description", Value::from("Stop Freefall (everything it is doing)"));
    props.insert("preferred_trigger", Value::from(monitor::STOP_SHORTCUT_TRIGGER));
    let shortcuts = vec![(monitor::STOP_SHORTCUT_ID, props)];
    let results = p
        .request(
            GS,
            "BindShortcuts",
            &token,
            &(ObjectPath::from(&session), shortcuts, "", o),
        )
        .map_err(|err| monitor::bind_error(err, &app_id, &registered))?;
    // Only a shortcut the compositor bound to real keys can stop the agent.
    let bound = results.get("shortcuts").map(|v| parse_shortcuts(v)).unwrap_or_default();
    monitor::bound_trigger(&bound).map_err(|err| monitor::bind_error(err, &app_id, &registered))?;
    let proxy = zbus::blocking::proxy::Builder::<zbus::blocking::Proxy>::new(&p.conn)
        .destination(DESTINATION)
        .map_err(e)?
        .path(OBJECT)
        .map_err(e)?
        .interface(GS)
        .map_err(e)?
        .cache_properties(CacheProperties::No)
        .build()
        .map_err(e)?;
    let activated = proxy.receive_signal("Activated").map_err(e)?;
    std::thread::Builder::new()
        .name("freefall-stop-shortcut".into())
        .spawn(move || {
            let _keep = (p, session.clone());
            for msg in activated {
                let Ok((handle, id, _ts, _o)) = msg
                    .body()
                    .deserialize::<(OwnedObjectPath, String, u64, HashMap<String, OwnedValue>)>()
                else {
                    continue;
                };
                if handle != session {
                    continue;
                }
                if let Some(ev) = monitor::shortcut_activated(&id)
                    && tx.send(ev).is_err()
                {
                    return;
                }
            }
        })
        .map_err(|err| format!("shortcut thread: {err}"))?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use freefall_client_core::plan::Mapping;
    use freefall_client_core::privacy::{self, CaptureScope};

    fn streams(props: HashMap<&'static str, Value<'static>>) -> Vec<Stream> {
        parse_streams(&Value::Value(Box::new(Value::from(vec![(99u32, props)]))))
    }

    #[test]
    fn a_stream_keeps_its_pipewire_serial() {
        let props = HashMap::from([
            ("source_type", Value::from(portal::SOURCE_MONITOR)),
            ("pipewire-serial", Value::from(4242u64)),
        ]);
        let want = Stream {
            node: 99,
            source_type: Some(portal::SOURCE_MONITOR),
            serial: Some(4242),
            ..Default::default()
        };
        assert_eq!(streams(props), vec![want]);
    }

    #[test]
    fn a_stream_without_a_serial_still_parses() {
        let props = HashMap::from([("size", Value::from((1920i32, 1080i32)))]);
        let want = Stream {
            node: 99,
            size: Some([1920, 1080]),
            ..Default::default()
        };
        assert_eq!(streams(props), vec![want]);
    }

    /// A Private-mode stream whose window check always passes.
    fn passing(target: TargetBinding) -> Option<PrivateStream> {
        Some(PrivateStream::new(target, Box::new(|_| Ok(()))))
    }

    /// Frames of a fixed size.
    pub(crate) struct Fixed(pub [u32; 2]);

    impl FrameSource for Fixed {
        fn latest(&self) -> Option<RawFrame> {
            let [width, height] = self.0;
            Some(RawFrame {
                width,
                height,
                buffer: self.0,
                stride: width as usize * 4,
                format: PixelFormat::BGRX,
                data: vec![0; width as usize * height as usize * 4],
            })
        }
    }

    #[test]
    fn hidpi_window_streams_map_points_to_pixels() {
        let target = TargetBinding { pid: 5, start_time: 6 };
        let stream = Stream {
            node: 41,
            position: None,
            size: Some([400, 300]),
            source_type: Some(portal::SOURCE_WINDOW),
            serial: None,
        };
        let mut c = PortalCapture::with_stream(None, stream, Box::new(Fixed([800, 600])), passing(target)).unwrap();
        let d = &c.displays()[0];
        assert_eq!([d.width_pt, d.height_pt, d.scale], [400.0, 300.0, 2.0]);
        let bounds = c.display_bounds(1).unwrap();
        assert_eq!(bounds, [0.0, 0.0, 400.0, 300.0]);
        let windows = c.windows();
        assert_eq!(windows[0].rect, [0.0, 0.0, 400.0, 300.0]);
        let scope = CaptureScope::Private {
            display: 1,
            binding: target,
            name: "Mail".into(),
        };
        let plan = privacy::plan_capture(&scope, bounds, &windows).unwrap();
        let frame = c.grab(1, &plan).unwrap();
        assert_eq!([frame.width, frame.height], [800, 600]);
        // The click at the frame's center lands at the window's center, in
        // the logical points RemoteInput sends.
        let m = Mapping {
            region: plan.region,
            frame: [frame.width, frame.height],
        };
        let (x, y) = m.to_global(400, 300).unwrap();
        assert_eq!([x.floor(), y.floor()], [200.0, 150.0]);
        // AT-SPI rects (points) scale onto the frame's pixels.
        assert_eq!(
            crate::atspi::to_frame([100, 75, 200, 150], plan.region, [frame.width, frame.height]),
            [200, 150, 400, 300]
        );
    }

    #[test]
    fn cropped_window_streams_keep_the_buffer_scale() {
        // GNOME: the window cut from a 2560 x 1600 buffer of a 1280 x 800
        // (logical) monitor at scale 2.
        struct Cropped;
        impl FrameSource for Cropped {
            fn latest(&self) -> Option<RawFrame> {
                let mut f = Fixed([640, 474]).latest()?;
                f.buffer = [2560, 1600];
                Some(f)
            }
        }
        let stream = Stream {
            node: 41,
            position: None,
            size: Some([1280, 800]),
            source_type: Some(portal::SOURCE_WINDOW),
            serial: None,
        };
        let target = TargetBinding { pid: 5, start_time: 6 };
        let c = PortalCapture::with_stream(None, stream, Box::new(Cropped), passing(target)).unwrap();
        assert_eq!(c.display_bounds(1), Some([0.0, 0.0, 320.0, 237.0]));
        assert_eq!(c.displays()[0].scale, 2.0);
    }

    /// Frames whose size the test changes.
    struct Resizable(Rc<Cell<[u32; 2]>>);

    impl FrameSource for Resizable {
        fn latest(&self) -> Option<RawFrame> {
            Fixed(self.0.get()).latest()
        }
    }

    fn window_stream(source_type: Option<u32>) -> Stream {
        Stream {
            node: 41,
            position: None,
            size: None,
            source_type,
            serial: None,
        }
    }

    /// Private mode for "Mail", whose one window is 320 x 228, on a
    /// 1280 x 800 monitor, with these other apps' windows.
    fn mail(others: Vec<(String, [i32; 2])>) -> Option<PrivateStream> {
        let desktop = portal::Desktop {
            target: vec![[320, 228]],
            others,
            monitors: vec![[1280, 800]],
        };
        let check: portal::WindowCheck = Box::new(move |frame| portal::check_window_size("Mail", frame, &desktop));
        Some(PrivateStream::new(TargetBinding { pid: 5, start_time: 6 }, check))
    }

    fn private_plan(c: &PortalCapture) -> CapturePlan {
        let b = c.display_bounds(1).unwrap();
        CapturePlan {
            region: b,
            keep: Some(vec![b]),
            windows: Some(1),
        }
    }

    #[test]
    fn a_wrong_first_frame_refuses_the_capture() {
        let frames = Box::new(Fixed([640, 480]));
        let e = PortalCapture::with_stream(
            None,
            window_stream(Some(portal::SOURCE_WINDOW)),
            frames,
            mail(Vec::new()),
        )
        .err()
        .unwrap();
        assert!(
            e.contains("no frame was sent") && e.contains("(640 x 480) is not a window of Mail"),
            "{e}"
        );
    }

    #[test]
    fn a_failed_size_check_stops_the_capture_for_good() {
        let size = Rc::new(Cell::new([320, 228]));
        let frames = Box::new(Resizable(size.clone()));
        let mut c = PortalCapture::with_stream(
            None,
            window_stream(Some(portal::SOURCE_WINDOW)),
            frames,
            mail(Vec::new()),
        )
        .unwrap();
        let plan = private_plan(&c);
        assert_eq!(c.windows().len(), 1);
        let frame = c.grab(1, &plan).unwrap();
        assert_eq!([frame.width, frame.height], [320, 228]);
        assert!(frame.owner.is_some());
        // The picked window grows into another size: refused.
        size.set([500, 400]);
        let e = c.grab(1, &plan).unwrap_err();
        assert!(e.contains("no further frames will be sent"), "{e}");
        assert!(c.windows().is_empty());
        // Back to the target's size: still refused for the rest of the run.
        size.set([320, 228]);
        let e = c.grab(1, &plan).unwrap_err();
        assert!(e.contains("restart the run to pick a window again"), "{e}");
        assert!(c.windows().is_empty());
    }

    #[test]
    fn private_mode_needs_a_window_stream() {
        let frames = Box::new(Fixed([320, 228]));
        let mut c = PortalCapture::with_stream(None, window_stream(None), frames, mail(Vec::new())).unwrap();
        assert!(c.windows().is_empty(), "no window source, no window");
        let plan = private_plan(&c);
        assert!(
            c.grab(1, &plan)
                .unwrap_err()
                .contains("Private mode without a window stream")
        );
    }

    #[test]
    fn a_size_another_window_shares_is_refused() {
        // A split sibling of the same size (Sway): the pick is ambiguous.
        let frames = Box::new(Fixed([320, 228]));
        let others = vec![("KeePassXC".to_string(), [320, 228])];
        let e = PortalCapture::with_stream(None, window_stream(Some(portal::SOURCE_WINDOW)), frames, mail(others))
            .err()
            .unwrap();
        assert!(
            e.contains("same size as other windows (KeePassXC)") && e.contains("cannot tell it is a window of Mail"),
            "{e}"
        );
        // Maximised: the frame fills the monitor's work area.
        let max = portal::Desktop {
            target: vec![[1280, 768]],
            others: Vec::new(),
            monitors: vec![[1280, 800]],
        };
        let check: portal::WindowCheck = Box::new(move |frame| portal::check_window_size("Mail", frame, &max));
        let private = Some(PrivateStream::new(TargetBinding { pid: 5, start_time: 6 }, check));
        let frames = Box::new(Fixed([1280, 768]));
        let e = PortalCapture::with_stream(None, window_stream(Some(portal::SOURCE_WINDOW)), frames, private)
            .err()
            .unwrap();
        assert!(e.contains("fills a monitor"), "{e}");
    }
}
