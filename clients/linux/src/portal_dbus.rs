//! Wayland backends over xdg-desktop-portal (Linux only): ScreenCast capture
//! (frames from PipeWire), RemoteDesktop input for drive mode, and the
//! GlobalShortcuts stop shortcut.
//!
//! Never run on real Linux by its author: cross-checked from macOS. Needs a
//! portal backend (GNOME, KDE, wlroots, Hyprland) and, for frames, the
//! `pipewire` feature.

use std::collections::HashMap;
use std::rc::Rc;
use std::sync::mpsc::{RecvTimeoutError, Sender};
use std::time::Duration;

use freefall_client_core::backend::{Capture, Frame, Input};
use freefall_client_core::plan::PlannedEvent;
use freefall_client_core::privacy::{CapturePlan, TargetBinding, WindowInfo};
use freefall_client_core::protocol::{DisplayInfo, Mode};
use zbus::blocking::{Connection, MessageIterator};
use zbus::proxy::CacheProperties;
use zbus::zvariant::{ObjectPath, OwnedFd, OwnedObjectPath, OwnedValue, Value};

use crate::input::{self, Op};
use crate::keysyms;
use crate::monitor;
use crate::pixels::{self, Canvas, PixelFormat};
use crate::portal::{self, DESTINATION, OBJECT, Stream};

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
        // Subscribe first so an immediate Response is queued. Only start a
        // waiter once the method succeeds: a rejected call has no Response
        // and a blocked iterator would keep the portal connection alive.
        let mut responses = proxy.receive_signal("Response").map_err(e)?;
        self.conn
            .call_method(Some(DESTINATION), OBJECT, Some(iface), method, body)
            .map_err(e)?;
        let (answer, answered) = std::sync::mpsc::channel();
        std::thread::Builder::new()
            .name("freefall-portal-response".into())
            .spawn(move || {
                let _ = answer.send(responses.next());
            })
            .map_err(|err| format!("portal thread: {err}"))?;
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

    /// Tell the portal which app this connection is (by its desktop file
    /// name). Must come before any other portal call on the connection.
    pub fn register(&self, app_id: &str) -> Result<(), String> {
        self.conn
            .call_method(
                Some(DESTINATION),
                OBJECT,
                Some("org.freedesktop.host.portal.Registry"),
                "Register",
                &(app_id, Options::new()),
            )
            .map(|_| ())
            .map_err(e)
    }

    /// Whether the desktop portal service answers at all.
    pub fn reachable(&self) -> Result<(), String> {
        self.conn
            .call_method(
                Some(DESTINATION),
                OBJECT,
                Some("org.freedesktop.DBus.Peer"),
                "Ping",
                &(),
            )
            .map(|_| ())
            .map_err(e)
    }

    /// A u32 property of a portal interface (`version`, `AvailableSourceTypes`);
    /// None when the portal lacks it.
    pub fn property_u32(&self, iface: &str, name: &str) -> Option<u32> {
        let msg = self
            .conn
            .call_method(
                Some(DESTINATION),
                OBJECT,
                Some("org.freedesktop.DBus.Properties"),
                "Get",
                &(iface, name),
            )
            .ok()?;
        let v: OwnedValue = msg.body().deserialize().ok()?;
        parse_u32(&v)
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
        // SelectSources is allowed only once per session. An unsupported
        // cursor mode closes it, so check first and let older portals default.
        let modes = self
            .conn
            .call_method(
                Some(DESTINATION),
                OBJECT,
                Some("org.freedesktop.DBus.Properties"),
                "Get",
                &(SC, "AvailableCursorModes"),
            )
            .ok()
            .and_then(|reply| reply.body().deserialize::<OwnedValue>().ok())
            .and_then(|value| u32::try_from(value).ok());
        let token = self.token();
        let o = source_options(&token, private, modes);
        self.request(SC, "SelectSources", &token, &(&handle, o))?;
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

fn source_options(token: &str, private: bool, cursor_modes: Option<u32>) -> Options<'_> {
    let mut o = Options::new();
    o.insert("handle_token", Value::from(token));
    o.insert("types", Value::from(portal::source_type(private)));
    o.insert("multiple", Value::from(false));
    if cursor_modes.is_some_and(|m| m & portal::CURSOR_EMBEDDED != 0) {
        o.insert("cursor_mode", Value::from(portal::CURSOR_EMBEDDED));
    }
    o
}

fn parse_u32(v: &Value) -> Option<u32> {
    let v = if let Value::Value(inner) = v { &**inner } else { v };
    match v {
        Value::U32(n) => Some(*n),
        _ => None,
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

// ------------------------------------------------------------------ frames

/// The newest frame PipeWire delivered.
#[derive(Debug, Clone)]
pub struct RawFrame {
    pub width: u32,
    pub height: u32,
    pub stride: usize,
    pub format: PixelFormat,
    pub data: Vec<u8>,
}

pub trait FrameSource {
    /// Pin one frame for the display bounds, private window and pixels of
    /// this capture cycle. A resize must not change the plan mid-grab.
    fn refresh(&mut self);
    fn current(&self) -> Option<&RawFrame>;
}

/// Capture over a portal stream.
pub struct PortalCapture {
    session: Rc<PortalSession>,
    frames: Box<dyn FrameSource>,
    /// Private mode: the app instance the user picked the window for.
    target: Option<TargetBinding>,
}

impl PortalCapture {
    pub fn new(session: Rc<PortalSession>, frames: Box<dyn FrameSource>, target: Option<TargetBinding>) -> Self {
        PortalCapture {
            session,
            frames,
            target,
        }
    }

    fn frame_size(&self) -> Option<[u32; 2]> {
        self.frames.current().map(|f| [f.width, f.height])
    }

    fn bounds(&self) -> Option<[f64; 4]> {
        let b = self.session.stream.bounds(self.frame_size())?;
        // A window stream is its own display: origin at 0,0.
        Some(if self.target.is_some() {
            [0.0, 0.0, b[2], b[3]]
        } else {
            b
        })
    }
}

impl Capture for PortalCapture {
    fn refresh(&mut self) {
        self.frames.refresh();
    }

    fn displays(&self) -> Vec<DisplayInfo> {
        let Some(b) = self.bounds() else { return Vec::new() };
        let scale = self.frame_size().map(|f| f[0] as f64 / b[2]).unwrap_or(1.0);
        vec![DisplayInfo {
            id: 1,
            width_pt: b[2],
            height_pt: b[3],
            scale,
            origin: [b[0], b[1]],
        }]
    }

    fn display_bounds(&self, display: u32) -> Option<[f64; 4]> {
        (display == 1).then(|| self.bounds()).flatten()
    }

    fn windows(&self) -> Vec<WindowInfo> {
        match self.target {
            Some(t) => portal::private_window(&self.session.stream, t, self.frame_size()),
            None => Vec::new(),
        }
    }

    fn grab(&mut self, _display: u32, plan: &CapturePlan) -> Result<Frame, String> {
        let f = self.frames.current().ok_or("no frame from the compositor yet")?;
        let bounds = self.bounds().ok_or("unknown stream size")?;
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
        let owner = match (plan.keep.is_some(), self.target) {
            (false, _) => None,
            // The compositor streams only the picked window.
            (true, Some(t)) if self.session.stream.source_type == Some(portal::SOURCE_WINDOW) => Some(t),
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
}

impl RemoteInput {
    pub fn new(session: Rc<PortalSession>) -> Self {
        RemoteInput { session }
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
        let s = &self.session;
        let handle = ObjectPath::from(&s.handle);
        let origin = s.stream.position.unwrap_or([0, 0]);
        for op in input::ops(events)? {
            match op {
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
                Op::Button { button, press } => s.notify(
                    "NotifyPointerButton",
                    &(&handle, Options::new(), keysyms::evdev_button(button), press as u32),
                )?,
                Op::Scroll { x_button, count } => {
                    let axis: u32 = if x_button >= 6 { 1 } else { 0 };
                    let steps = if x_button == 4 || x_button == 6 {
                        -(count as i32)
                    } else {
                        count as i32
                    };
                    s.notify("NotifyPointerAxisDiscrete", &(&handle, Options::new(), axis, steps))?
                }
                Op::Key { keysym, press } => s.notify(
                    "NotifyKeyboardKeysym",
                    &(&handle, Options::new(), keysym as i32, press as u32),
                )?,
                Op::Sleep { ms } => std::thread::sleep(std::time::Duration::from_millis(ms)),
            }
        }
        Ok("hid-events")
    }
}

// ------------------------------------------------------------------ stop shortcut

const GS: &str = "org.freedesktop.portal.GlobalShortcuts";
const SESSION: &str = "org.freedesktop.portal.Session";
const BUS: &str = "org.freedesktop.DBus";

/// The shortcut monitor has its own bus connection. Queue the signals before
/// BindShortcuts so an immediate activation or revocation cannot be missed.
fn shortcut_signals(conn: &Connection, session: &OwnedObjectPath) -> zbus::Result<(MessageIterator, String)> {
    use zbus::{MatchRule, message::Type};
    let messages = MessageIterator::from(conn);
    let bus = zbus::blocking::fdo::DBusProxy::new(conn)?;
    let signal = || MatchRule::builder().msg_type(Type::Signal);
    bus.add_match_rule(
        signal()
            .sender(BUS)?
            .interface(BUS)?
            .member("NameOwnerChanged")?
            .add_arg(DESTINATION)?
            .build(),
    )?;
    let owner = bus.get_name_owner(DESTINATION.try_into()?)?.to_string();
    bus.add_match_rule(signal().sender(owner.as_str())?.path(OBJECT)?.interface(GS)?.build())?;
    bus.add_match_rule(
        signal()
            .sender(owner.as_str())?
            .path(session.as_str())?
            .interface(SESSION)?
            .member("Closed")?
            .build(),
    )?;
    Ok((messages, owner))
}

fn shortcut_stop(msg: &zbus::Message, owner: &str, session: &OwnedObjectPath) -> bool {
    if msg.message_type() != zbus::message::Type::Signal {
        return false;
    }
    let h = msg.header();
    let sender = h.sender().map(|s| s.as_str());
    let interface = h.interface().map(|i| i.as_str());
    let member = h.member().map(|m| m.as_str());
    let path = h.path().map(|p| p.as_str());
    if (sender, interface, member) == (Some(BUS), Some(BUS), Some("NameOwnerChanged")) {
        return msg
            .body()
            .deserialize::<(&str, &str, &str)>()
            .is_ok_and(|(name, old, _)| name == DESTINATION && old == owner);
    }
    if sender != Some(owner) {
        return false;
    }
    match (interface, member, path) {
        (Some(SESSION), Some("Closed"), Some(p)) => p == session.as_str(),
        (Some(GS), Some("Activated"), Some(OBJECT)) => msg
            .body()
            .deserialize::<(OwnedObjectPath, String, u64, HashMap<String, OwnedValue>)>()
            .is_ok_and(|(handle, id, _, _)| handle == *session && monitor::shortcut_activated(&id).is_some()),
        (Some(GS), Some("ShortcutsChanged"), Some(OBJECT)) => {
            type Shortcuts = Vec<(String, HashMap<String, OwnedValue>)>;
            let Ok((handle, shortcuts)) = msg.body().deserialize::<(OwnedObjectPath, Shortcuts)>() else {
                return true;
            };
            handle == *session
                && !shortcuts.iter().any(|(id, props)| {
                    id == monitor::STOP_SHORTCUT_ID
                        && props
                            .get("trigger_description")
                            .is_some_and(|v| matches!(&**v, Value::Str(s) if !s.as_str().trim().is_empty()))
                })
        }
        _ => false,
    }
}

/// Bind the stop shortcut through the GlobalShortcuts portal and report its
/// activations from a thread. Fails when the portal backend lacks it.
///
/// Keys the compositor reports count at once. Without them (Hyprland's portal
/// never reports them) and with `confirm`, one press within
/// `CONFIRM_SECONDS` proves the shortcut works; that press stops nothing.
pub fn start_shortcut_monitor(tx: Sender<monitor::Signal>, confirm: bool) -> Result<(), String> {
    let mut p = Portal::connect()?;
    // An unsandboxed client must name an app id on the bus before it can bind
    // GlobalShortcuts; GNOME refuses with "An app id is required" (public
    // #906). Registering must be the connection's first portal call, and it
    // is best-effort: older portals have no Registry (monitor::bind_error).
    let app_id = monitor::app_id(std::env::var("FREEFALL_APP_ID").ok());
    let registered = p.register(&app_id);
    let session = p.create_session(GS)?;
    let (messages, owner) = shortcut_signals(&p.conn, &session).map_err(e)?;
    let token = p.token();
    let mut o = Options::new();
    o.insert("handle_token", Value::from(token.as_str()));
    let mut props: HashMap<&str, Value> = HashMap::new();
    props.insert("description", Value::from("Stop Freefall (everything it is doing)"));
    props.insert("preferred_trigger", Value::from(monitor::STOP_SHORTCUT_TRIGGER));
    let shortcuts = vec![(monitor::STOP_SHORTCUT_ID, props)];
    // Drain the bounded message queue while the dialog is open. The
    // iterator keeps this dedicated connection alive after binding.
    // Only a matching activation after the prompt can confirm an unlabelled
    // binding. Revocation and a lost bus always stop the run.
    use std::sync::{
        Arc,
        atomic::{AtomicBool, Ordering},
    };
    let waiting = Arc::new(AtomicBool::new(false));
    let confirming = waiting.clone();
    let (confirmed, on_confirm) = std::sync::mpsc::channel();
    let watched = session.clone();
    std::thread::Builder::new()
        .name("freefall-stop-shortcut".into())
        .spawn(move || {
            for message in messages {
                let Ok(msg) = message else { break };
                if shortcut_stop(&msg, &owner, &watched) {
                    let activated = msg.header().member().is_some_and(|m| m.as_str() == "Activated");
                    if activated && confirming.swap(false, Ordering::SeqCst) && confirmed.send(()).is_ok() {
                        continue;
                    }
                    break;
                }
            }
            // ChannelMonitor reports the disconnected sender as one stop,
            // including when the bus itself disappears.
            drop(tx);
        })
        .map_err(|err| format!("shortcut thread: {err}"))?;
    let bound = p
        .request(
            GS,
            "BindShortcuts",
            &token,
            &(ObjectPath::from(&session), shortcuts, "", o),
        )
        .and_then(|results| {
            let keys = results.get("shortcuts").map(|v| parse_shortcuts(v)).unwrap_or_default();
            if monitor::needs_confirmation(&keys, confirm)? {
                eprintln!("{}", monitor::confirm_prompt(&app_id));
                waiting.store(true, Ordering::SeqCst);
                match on_confirm.recv_timeout(Duration::from_secs(monitor::CONFIRM_SECONDS)) {
                    Ok(()) => eprintln!("stop shortcut confirmed"),
                    Err(RecvTimeoutError::Timeout) => return Err("stop shortcut confirmation timed out".into()),
                    Err(RecvTimeoutError::Disconnected) => {
                        return Err("stop shortcut was lost before confirmation".into());
                    }
                }
            }
            Ok(())
        });
    if let Err(err) = bound {
        // Do not leave a blocked signal reader behind after cancellation.
        let _ = p.conn.close();
        return Err(monitor::bind_error(err, &app_id, &registered));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use zbus::Message;

    const OWNER: &str = ":1.42";
    const HERE: &str = "/org/freedesktop/portal/desktop/session/test/here";
    const OTHER: &str = "/org/freedesktop/portal/desktop/session/test/other";

    fn stops(msg: Message) -> bool {
        shortcut_stop(&msg, OWNER, &OwnedObjectPath::try_from(HERE).unwrap())
    }

    #[test]
    fn changes_must_leave_a_bound_stop_shortcut() {
        let changed = |path: &str, trigger: Option<&str>| {
            let mut shortcuts = Vec::new();
            if let Some(t) = trigger {
                let props = HashMap::from([("trigger_description", Value::from(t))]);
                shortcuts.push((monitor::STOP_SHORTCUT_ID, props));
            }
            Message::signal(OBJECT, GS, "ShortcutsChanged")
                .unwrap()
                .sender(OWNER)
                .unwrap()
                .build(&(ObjectPath::try_from(path).unwrap(), shortcuts))
                .unwrap()
        };
        assert!(stops(changed(HERE, None)));
        assert!(stops(changed(HERE, Some(" "))));
        assert!(!stops(changed(HERE, Some("Ctrl+Alt+X"))));
        assert!(!stops(changed(OTHER, None)));
    }

    #[test]
    fn stop_only_for_our_shortcut_and_session() {
        let activated = |path: &str, id: &str| {
            Message::signal(OBJECT, GS, "Activated")
                .unwrap()
                .sender(OWNER)
                .unwrap()
                .build(&(ObjectPath::try_from(path).unwrap(), id, 1u64, Options::new()))
                .unwrap()
        };
        assert!(stops(activated(HERE, monitor::STOP_SHORTCUT_ID)));
        assert!(!stops(activated(HERE, "other")));
        assert!(!stops(activated(OTHER, monitor::STOP_SHORTCUT_ID)));

        let closed = |path: &str, sender: &str| {
            Message::signal(path, SESSION, "Closed")
                .unwrap()
                .sender(sender)
                .unwrap()
                .build(&Options::new())
                .unwrap()
        };
        assert!(stops(closed(HERE, OWNER)));
        assert!(!stops(closed(OTHER, OWNER)));
        assert!(!stops(closed(HERE, ":1.77")));
    }

    #[test]
    fn portal_exit_or_replacement_ends_the_session() {
        let change = |name: &str, old: &str, new: &str| {
            Message::signal("/org/freedesktop/DBus", BUS, "NameOwnerChanged")
                .unwrap()
                .sender(BUS)
                .unwrap()
                .build(&(name, old, new))
                .unwrap()
        };
        assert!(stops(change(DESTINATION, OWNER, "")));
        assert!(stops(change(DESTINATION, OWNER, ":1.12")));
        assert!(!stops(change(DESTINATION, "", OWNER)));
        assert!(!stops(change("org.example.Other", OWNER, "")));
    }

    #[test]
    fn select_sources_only_requests_an_advertised_embedded_cursor() {
        // Missing on ScreenCast v1, hidden only, or hidden and metadata.
        for modes in [None, Some(1), Some(1 | 4)] {
            let options = source_options("token", true, modes);
            assert!(!options.contains_key("cursor_mode"));
            assert_eq!(options["types"], Value::from(portal::SOURCE_WINDOW));
            assert_eq!(options["multiple"], Value::from(false));
        }
        let options = source_options("token", false, Some(1 | 2 | 4));
        assert_eq!(options["cursor_mode"], Value::from(portal::CURSOR_EMBEDDED));
        assert_eq!(options["types"], Value::from(portal::SOURCE_MONITOR));
    }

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

    #[test]
    #[ignore = "starts a private dbus-daemon"]
    fn rejected_request_releases_the_bus_connection() {
        use zbus::blocking::fdo::DBusProxy;

        let bus = crate::test_bus::TestBus::start();
        let connect = || bus.connection().method_timeout(CALL_TIMEOUT).build().unwrap();
        // Own the name on the private bus, but expose no portal methods.
        let service = connect();
        service.request_name(DESTINATION).unwrap();
        let _server = service.object_server();
        let client = Portal {
            conn: connect(),
            tokens: 0,
        };
        let name = client.conn.unique_name().unwrap().to_owned();
        let dbus = DBusProxy::new(&service).unwrap();
        assert!(dbus.name_has_owner(name.clone().into()).unwrap());
        let err = client
            .request("org.freedesktop.portal.ScreenCast", "CreateSession", "test", &())
            .unwrap_err();
        assert!(err.contains("Unknown"), "{err}");
        drop(client);
        // A thread still waiting for Response would keep the name alive.
        for _ in 0..100 {
            if !dbus.name_has_owner(name.clone().into()).unwrap() {
                return;
            }
            std::thread::sleep(Duration::from_millis(10));
        }
        panic!("a rejected portal call kept its connection open");
    }
}
