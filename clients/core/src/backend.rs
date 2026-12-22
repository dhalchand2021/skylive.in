//! The OS seams. Each client implements these for its platform; `fakes`
//! implements them for tests on any OS.

use crate::draw::DrawItem;
use crate::plan::{PlannedEvent, PointerSpeed};
use crate::privacy::{AxNode, CapturePlan, OcrLine, ProcessProbe, TargetBinding, WindowInfo};
use crate::protocol::{AxElement, DisplayInfo, Mode};
use crate::voice::AudioStartError;

/// One encoded frame.
#[derive(Debug, Clone)]
pub struct Frame {
    pub jpeg: Vec<u8>,
    pub width: u32,
    pub height: u32,
    /// The process the pixels came from: Some(binding) for a Private-mode
    /// frame built only from that process's windows, None for full screen.
    pub owner: Option<TargetBinding>,
    /// What the change gate says about this frame.
    pub change: Change,
}

/// The change gate's verdict for one captured frame.
#[derive(Debug, Clone, PartialEq)]
pub enum Change {
    /// Send the frame: the changed region `[x, y, w, h]` in frame pixels
    /// (`[]` = heartbeat, the same picture as the last frame).
    Send(Vec<i64>),
    /// Nothing changed and the heartbeat is not due: send nothing.
    Quiet,
}

impl Default for Change {
    fn default() -> Self {
        Change::Send(Vec::new())
    }
}

pub trait Capture {
    /// Re-read the display layout before bounds are used for a frame
    /// (#748). Default: no-op for backends that already read live
    /// coordinates (X11) or cannot change (portal snapshots). The session
    /// calls this at the top of every capture cycle.
    fn refresh(&mut self) {}
    fn displays(&self) -> Vec<DisplayInfo>;
    /// `[x, y, w, h]` of a display in global points.
    fn display_bounds(&self, display: u32) -> Option<[f64; 4]>;
    /// Top-level windows with their owning process (for Private mode).
    fn windows(&self) -> Vec<WindowInfo>;
    /// App instances hidden from capture (`--exclude-app NAME`, the
    /// `exclude=` setting): never sent, even in a full-screen frame.
    fn excluded(&self) -> Vec<TargetBinding> {
        Vec::new()
    }
    /// Capture what `plan` allows: its region, masked to `plan.keep` when set
    /// and blacked out where `plan.hide` says. Windows: Windows.Graphics.Capture
    /// (per window in Private mode). Linux: X11 per-window capture, or the
    /// ScreenCast portal on Wayland.
    fn grab(&mut self, display: u32, plan: &CapturePlan) -> Result<Frame, String>;
}

#[derive(Debug, Clone, PartialEq)]
pub enum AxAction {
    Press,
    Focus,
    Insert(String),
}

pub trait Accessibility {
    /// The bound target's accessibility tree, rects in pixels of the frame
    /// that shows `region` at `frame` size. Reads only that process.
    /// Windows: UI Automation. Linux: AT-SPI.
    fn tree(&mut self, target: TargetBinding, region: [f64; 4], frame: [u32; 2]) -> Result<Vec<AxNode>, String>;
    /// Act on an element without the pointer (invoke, focus, set value).
    /// Returns the `observed.via` value: ax-press, ax-focus, ax-insert, ax-value.
    fn act(&mut self, target: TargetBinding, element: &AxElement, action: &AxAction) -> Result<&'static str, String>;
    /// Background `press control+a`: select all the text in the target's
    /// focused text field (never a password field) and verify that the
    /// selection covers the whole field. Returns the field's description for
    /// the local log, or None when the target has no focused text field.
    fn select_all(&mut self, _target: TargetBinding) -> Result<Option<String>, String> {
        Ok(None)
    }
    /// Background `type` after a verified select-all: replace the field's
    /// text with `text` and verify the field now holds it. Refuses when the
    /// selection changed (`stale_target`) or the write cannot be verified
    /// (`replacement_unverified`), never appending to an ambiguous field.
    fn replace_selection(&mut self, _target: TargetBinding, _text: &str) -> Result<(), String> {
        Err("replacement_unverified".into())
    }
    /// The password fields' frames of `target` in global points
    /// (`[x, y, w, h]`): frames only, never their values, so nothing is
    /// drawn over one. Windows: UI Automation `IsPassword`.
    fn secure_fields(&mut self, _target: TargetBinding) -> Result<Vec<[f64; 4]>, String> {
        Ok(Vec::new())
    }
    /// The bound page's current URL when the app exposes one (web DOM).
    fn page_url(&self, _target: TargetBinding) -> Option<String> {
        None
    }
}

pub trait Input {
    /// `input_backend` in session.create.
    fn name(&self) -> &'static str;
    /// Post events. Background mode delivers to `target` only (no pointer
    /// takeover); drive mode posts system input. Returns `observed.via`.
    fn post(
        &mut self,
        events: &[PlannedEvent],
        mode: Mode,
        target: Option<TargetBinding>,
    ) -> Result<&'static str, String>;
    /// Keys and buttons the agent holds down now (`plan::Held::names`). A
    /// backend that posts system input tracks them, leaves them out of its
    /// "user holds a modifier" check, and lets go of them in `release_all`.
    fn held(&self) -> Vec<String> {
        Vec::new()
    }
    /// Let go of everything the agent holds; returns what was released. The
    /// session calls it on Esc twice, user takeover, a failed post, `release
    /// all` and exit. A backend whose post fails part way through also
    /// releases before returning the error.
    fn release_all(&mut self) -> Result<Vec<String>, String> {
        Ok(Vec::new())
    }
    /// Let go as a stop does (Esc twice, takeover, a failed post, exit): a
    /// held mouse button first goes back to where it went down
    /// (`Held::let_go_events`), so the control it was dragged onto does not
    /// fire. Backends that hold a button override it.
    fn let_go(&mut self) -> Result<Vec<String>, String> {
        self.release_all()
    }
    /// How fast the agent's pointer moves in Drive mode. A backend that posts
    /// system input glides its own moves at this speed; the user's own mouse
    /// moves are never paced.
    fn set_pointer_speed(&mut self, speed: PointerSpeed) {
        let _ = speed;
    }
}

/// What `open "name"` names on this OS: an app or a folder.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum OpenKind {
    App,
    Folder,
}

impl OpenKind {
    pub fn as_str(self) -> &'static str {
        match self {
            OpenKind::App => "app",
            OpenKind::Folder => "folder",
        }
    }
}

/// The desktop around the session: opening apps and folders, and where the
/// pointer and the frontmost app are (`client.state`, instant commands).
pub trait Desktop {
    /// The app or folder `open "name"` names, without launching it.
    fn resolve_open(&self, name: &str) -> Option<OpenKind>;
    /// Open it. `activate`: bring an app to the front (Drive); background
    /// opens without taking focus.
    fn open(&mut self, name: &str, activate: bool) -> Result<(), String>;
    /// The user's pointer in global points; None when it cannot be read.
    fn pointer(&self) -> Option<[f64; 2]> {
        None
    }
    /// The frontmost app instance (its pid plus start time).
    fn frontmost(&self) -> Option<TargetBinding> {
        None
    }
    /// The app's name (no path, no window title) for a reported instance,
    /// when the client can tell: per-app notes are matched by it on the
    /// whole screen. None whenever the name is unknown.
    fn app_name(&self, _binding: TargetBinding) -> Option<String> {
        None
    }
    /// The app instance owning the topmost window at a global point (for
    /// the password-field check of full-screen drawings).
    fn target_at(&self, _point: [f64; 2]) -> Option<TargetBinding> {
        None
    }
}

/// Spoken replies (`say` lines, Settings > "Also speak replies"): the
/// on-device system voice or a cloud voice. Off by default: the session
/// still calls `configure` with the choice; speech is only read when the
/// user turned it on or asked for a test reply.
pub trait Speech {
    /// Whether this client can speak at all (`voice.out` in session.create).
    fn available(&self) -> bool {
        false
    }
    /// The spoken-reply choice: on or off, `system` (on this PC) or
    /// `openai` (cloud), and the voice name (empty = the default).
    fn configure(&mut self, _enabled: bool, _engine: &str, _voice: &str) {}
    /// Queue one line; lines play in order. The talk key, Esc or a stop
    /// silences them.
    fn speak(&mut self, _text: &str) {}
    /// Silence now: the talk key, Esc, a stop or a new line to read.
    fn stop(&mut self) {}
}

/// A client that cannot speak (the Linux preview): `say` lines are only
/// written on screen.
pub struct NoSpeech;

impl Speech for NoSpeech {}

/// Push-to-talk microphone capture: PCM16 24 kHz mono chunks, the same
/// format the brain transcribes. Opening the microphone only happens
/// while the user holds the talk key, or continuously while Live is on.
pub trait AudioInput {
    /// Whether this client can capture a microphone at all (`live` in
    /// session.create).
    fn available(&self) -> bool {
        false
    }
    /// Input devices this OS lists, never opening one (`microphone` choice).
    fn devices(&self) -> Vec<String> {
        Vec::new()
    }
    /// Open the microphone (`device`: None = the system default), refused
    /// with a reason the user can act on when it cannot start.
    fn start(&mut self, _device: Option<&str>) -> Result<(), AudioStartError> {
        Err(AudioStartError::Unavailable)
    }
    /// Chunks captured since the last call (each even-length PCM16).
    fn poll(&mut self) -> Result<Vec<Vec<u8>>, AudioStartError> {
        Ok(Vec::new())
    }
    /// Stop capture; the last chunks go to the brain before
    /// `input.audio.end`.
    fn stop(&mut self) -> Vec<Vec<u8>> {
        Vec::new()
    }
    fn running(&self) -> bool {
        false
    }
}

/// A client without a microphone (the Linux preview): push to talk opens
/// nothing.
pub struct NoAudio;

impl AudioInput for NoAudio {}

/// The live model's voice: raw PCM16 24 kHz mono chunks (media kind 3)
/// played as they stream in. `stop` drops whatever is still queued (barge-in,
/// Live off, Esc, the talk key).
pub trait AudioOutput {
    fn available(&self) -> bool {
        false
    }
    fn write(&mut self, _pcm: &[u8]) -> Result<(), String> {
        Ok(())
    }
    fn stop(&mut self) {}
}

/// A client without live voice playback (the Linux preview): voice-out
/// frames are dropped.
pub struct NoAudioOutput;

impl AudioOutput for NoAudioOutput {}

/// The clipboard: `copy X Y W H` puts the brain's picture on it, and the
/// answer card's Copy puts the answer's text on it.
pub trait Clipboard {
    /// Put the PNG on the clipboard, replacing what was there.
    fn write_png(&mut self, png: &[u8]) -> Result<(), String>;
    /// Put plain text on the clipboard, replacing what was there.
    fn write_text(&mut self, text: &str) -> Result<(), String>;
    /// The clipboard's current plain text, when it can be read.
    fn read_text(&mut self) -> Result<Option<String>, String> {
        Ok(None)
    }
    /// The clipboard's current picture bytes, when it can be read.
    fn read_png(&mut self) -> Result<Option<Vec<u8>>, String> {
        Ok(None)
    }
}

/// A client without a desktop (the Linux preview): no app or folder opens and
/// there is no pointer or clipboard.
pub struct NoDesktop;

impl Desktop for NoDesktop {
    fn resolve_open(&self, _name: &str) -> Option<OpenKind> {
        None
    }
    fn open(&mut self, _name: &str, _activate: bool) -> Result<(), String> {
        Err("bad_command: this client cannot open apps or folders".into())
    }
}

pub struct NoClipboard;

impl Clipboard for NoClipboard {
    fn write_png(&mut self, _png: &[u8]) -> Result<(), String> {
        Err("copy_failed".into())
    }
    fn write_text(&mut self, _text: &str) -> Result<(), String> {
        Err("clipboard: refused".into())
    }
}

/// The overlay: the click-through drawing layer, the companion and Guide's
/// pointer, one panel per display. Every drawing, pointer and card is placed
/// by [`crate::draw`]; the overlay draws it and reports clicks back.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum CompanionState {
    #[default]
    Idle,
    Working,
    Paused,
    Listening,
    Waiting,
    Error,
    Confirm,
    Done,
}

/// The companion's status: its animation and line, a confirmation
/// waiting for Now or Cancel, and the microphone level 0..1 while listening.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct Companion {
    pub state: CompanionState,
    pub label: String,
    pub confirm: Option<String>,
    pub remaining_s: f64,
    pub mic_level: f64,
}

/// Where Guide pointed: a ring and an optional label, until when.
#[derive(Debug, Clone, PartialEq)]
pub struct GuidePointer {
    pub x: f64,
    pub y: f64,
    pub label: Option<String>,
    pub until: f64,
}

/// One overlay frame: the drawings on screen (global points), the companion,
/// a guide pointer, the clock, and whether the drawing layer reaches the
/// model's frames (`draw.visible`).
#[derive(Debug, Clone, PartialEq)]
pub struct OverlayView {
    pub items: Vec<DrawItem>,
    pub companion: Companion,
    pub pointer: Option<GuidePointer>,
    pub now: f64,
    pub visible_to_model: bool,
    pub drawings: bool,
}

/// What a click on the overlay asks the session to do: Copy the answer to
/// the clipboard, Insert it (through `answer.insert`), or dismiss a drawing.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum OverlayEvent {
    Copy(String),
    Insert(String),
    Close(String),
}

pub trait Overlay {
    /// Show this frame (`now` is session time; animations are computed from
    /// the items' times and the companion's state).
    fn show(&mut self, view: &OverlayView) -> Result<(), String>;
    /// Clicks on the overlay since the last call.
    fn poll(&mut self) -> Vec<OverlayEvent> {
        Vec::new()
    }
}

/// A client without an overlay (the Linux preview): drawings are
/// acknowledged and shown nowhere.
pub struct NoOverlay;

impl Overlay for NoOverlay {
    fn show(&mut self, _view: &OverlayView) -> Result<(), String> {
        Ok(())
    }
}

/// Local-only screen OCR: text lines and boxes in the captured frame's pixels.
/// The engine is the OS's own (Windows.Media.Ocr on Windows, Vision on
/// macOS); no image or text leaves the computer.
pub trait Ocr {
    fn available(&self) -> bool {
        false
    }
    fn recognize(&mut self, _jpeg: &[u8], _width: u32, _height: u32) -> Result<Vec<OcrLine>, String> {
        Ok(Vec::new())
    }
}

/// A client without OCR (the Linux preview): no OCR rows.
pub struct NoOcr;

impl Ocr for NoOcr {}

/// Optional numbered Set-of-Mark markers: drawn on the copy of the screenshot
/// sent to the model, never on the user's screen, with the element's number
/// from its table so the model can match `#N` to the mark. Works in pixels of
/// that copy, for accessibility and OCR elements alike.
pub trait Markers {
    fn available(&self) -> bool {
        false
    }
    fn draw(&mut self, _jpeg: &[u8], _width: u32, _height: u32, _marks: &[(u32, [i64; 4])]) -> Result<Vec<u8>, String> {
        Ok(Vec::new())
    }
}

/// A client without Set-of-Mark markers (the Linux preview): the frame is sent
/// as captured.
pub struct NoMarkers;

impl Markers for NoMarkers {}

/// Every OS seam a client needs, boxed so the session is OS-neutral.
pub struct Backends {
    pub capture: Box<dyn Capture>,
    pub ax: Box<dyn Accessibility>,
    pub ocr: Box<dyn Ocr>,
    pub markers: Box<dyn Markers>,
    pub input: Box<dyn Input>,
    pub probe: Box<dyn ProcessProbe>,
    pub desktop: Box<dyn Desktop>,
    pub clipboard: Box<dyn Clipboard>,
    pub overlay: Box<dyn Overlay>,
    pub speech: Box<dyn Speech>,
    pub audio: Box<dyn AudioInput>,
    pub audio_out: Box<dyn AudioOutput>,
}
