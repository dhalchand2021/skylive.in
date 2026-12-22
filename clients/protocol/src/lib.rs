//! Client <-> brain wire contract, v1, shared by the Rust clients and the
//! Rust brain. The source of truth is `protocol/freefall-protocol.v1.json`;
//! `clients/core/tests/spec.rs` checks the client side of this file against
//! it and `clients/protocol/tests/spec.rs` the brain side ([`brain`]).
//!
//! The client payload types below are what the Windows and Linux clients
//! send (a subset of each schema). [`brain`] holds what the brain receives:
//! every field of every client-to-brain payload.

pub mod brain;

use serde::{Deserialize, Serialize};
use serde_json::Value;

pub const SESSION_PATH: &str = "/v1/session";
pub const DEFAULT_BRAIN_URL: &str = "ws://127.0.0.1:8765/v1/session";

pub mod ev {
    // client -> brain
    pub const SESSION_CREATE: &str = "session.create";
    pub const INPUT_TEXT_APPEND: &str = "input.text.append";
    pub const INPUT_AUDIO_END: &str = "input.audio.end";
    pub const COMMAND_RESULTS: &str = "computer.command.results";
    pub const INPUT_NACK: &str = "computer.input.nack";
    pub const TASK_ACTIVATE: &str = "task.activate";
    pub const TASK_DISMISS: &str = "task.dismiss";
    pub const TASK_FINISH: &str = "task.finish";
    pub const CONFIRM_REPLY: &str = "confirm.reply";
    pub const CLIENT_STATE: &str = "client.state";
    pub const FRAME_META: &str = "media.frame.meta";
    pub const LIVE_START: &str = "live.start";
    pub const LIVE_STOP: &str = "live.stop";
    pub const AX_RESULT: &str = "ax.result";
    pub const AX_ELEMENTS: &str = "ax.elements";
    /// macOS app companion events; this skeleton does not send them yet.
    pub const MEMORY_SET: &str = "memory.set";
    pub const ROUTINES_SET: &str = "routines.set";
    /// Type an answer into the focused field (safety gate and mode apply).
    pub const ANSWER_INSERT: &str = "answer.insert";
    /// The user cleared or dismissed a drawing, a drawing moved, or the user
    /// paused or resumed drawing (x-draw).
    pub const DRAW_EVENT: &str = "draw.event";
    // brain -> client
    pub const SESSION_CREATED: &str = "session.created";
    pub const LABEL_UPDATED: &str = "computer.label.updated";
    pub const COMMANDS: &str = "computer.commands";
    pub const SAFETY_STARTED: &str = "computer.safety.started";
    pub const SAFETY_FINISHED: &str = "computer.safety.finished";
    pub const CONFIRM_REQUEST: &str = "confirm.request";
    pub const INK_DRAW: &str = "ink.draw";
    pub const SAY: &str = "say";
    pub const TASK_UPDATED: &str = "task.updated";
    pub const CLOCK_REPORT: &str = "clock.report";
    pub const ERROR: &str = "error";
    pub const LIVE_STATE: &str = "live.state";
    pub const LIVE_TRANSCRIPT: &str = "live.transcript";
    pub const LIVE_ACTIVITY: &str = "live.activity";
    pub const AX_QUERY: &str = "ax.query";
}

pub const CLIENT_TO_BRAIN: [&str; 19] = [
    ev::SESSION_CREATE,
    ev::INPUT_TEXT_APPEND,
    ev::INPUT_AUDIO_END,
    ev::COMMAND_RESULTS,
    ev::INPUT_NACK,
    ev::TASK_ACTIVATE,
    ev::TASK_DISMISS,
    ev::TASK_FINISH,
    ev::CONFIRM_REPLY,
    ev::CLIENT_STATE,
    ev::FRAME_META,
    ev::LIVE_START,
    ev::LIVE_STOP,
    ev::AX_RESULT,
    ev::AX_ELEMENTS,
    ev::MEMORY_SET,
    ev::ROUTINES_SET,
    ev::ANSWER_INSERT,
    ev::DRAW_EVENT,
];
pub const BRAIN_TO_CLIENT: [&str; 15] = [
    ev::SESSION_CREATED,
    ev::LABEL_UPDATED,
    ev::COMMANDS,
    ev::SAFETY_STARTED,
    ev::SAFETY_FINISHED,
    ev::CONFIRM_REQUEST,
    ev::INK_DRAW,
    ev::SAY,
    ev::TASK_UPDATED,
    ev::CLOCK_REPORT,
    ev::ERROR,
    ev::LIVE_STATE,
    ev::LIVE_TRANSCRIPT,
    ev::LIVE_ACTIVITY,
    ev::AX_QUERY,
];

/// Capabilities this client implements: reading the tree (`ax.query`),
/// element tables on a bound target (`ax.elements`), drawings on the
/// overlay (`draw`), spoken replies (`voice.out`, when the client can
/// speak), and always-on Live voice and screen sessions (`live`, when the
/// client can capture audio and play the live model's voice).
pub const CAPABILITIES: [&str; 5] = ["ax.query", "ax.elements", "draw", "voice.out", "live"];
/// Lets the drawing layer into the frames the model sees (FullScreen capture
/// only, with drawings visible).
pub const CAP_DRAW_VISIBLE: &str = "draw.visible";
/// Local screen OCR: when the accessibility table is empty and in full-screen
/// sessions, the client reads text lines with the OS's own OCR engine and sends
/// them as an element table (`source: "ocr"`, untrusted screen text). No
/// image or text goes to any cloud OCR service.
pub const CAP_OCR: &str = "ocr";

#[derive(Serialize, Deserialize, Debug, Clone, Copy, PartialEq, Eq, Default)]
#[serde(rename_all = "kebab-case")]
pub enum Mode {
    /// Plan every event, post nothing. The default.
    #[default]
    DryRun,
    /// Act on the bound target app only, without the user's pointer.
    Background,
    /// Post real input; needs explicit drive consent.
    Drive,
    /// Explain, point and draw; never act. The client refuses every
    /// input-posting command itself, whatever the brain sends.
    Guide,
}

impl Mode {
    pub fn as_str(self) -> &'static str {
        match self {
            Mode::DryRun => "dry-run",
            Mode::Background => "background",
            Mode::Drive => "drive",
            Mode::Guide => "guide",
        }
    }
    pub fn parse(s: &str) -> Option<Mode> {
        match s {
            "dry-run" => Some(Mode::DryRun),
            "background" => Some(Mode::Background),
            "drive" => Some(Mode::Drive),
            "guide" => Some(Mode::Guide),
            _ => None,
        }
    }
    /// Modes where nothing is ever posted to an app.
    pub fn posts_nothing(self) -> bool {
        matches!(self, Mode::DryRun | Mode::Guide)
    }
}

/// `platform` in session.create: which keyboard the planner writes for
/// (ctrl shortcuts on Windows and Linux, cmd on macOS).
pub const PLATFORMS: [&str; 3] = ["macos", "windows", "linux"];

/// The platform a client binary declares, from its name: "freefall-windows/…"
/// is windows, "freefall-linux/…" linux. Other names (tests) declare none and
/// the brain assumes macOS.
pub fn platform_of(client_name: &str) -> Option<&'static str> {
    let base = client_name.split('/').next().unwrap_or_default();
    match base {
        "freefall-windows" => Some("windows"),
        "freefall-linux" => Some("linux"),
        _ => None,
    }
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct Envelope {
    #[serde(rename = "type")]
    pub kind: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub id: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub session: Option<String>,
    #[serde(default)]
    pub ts: f64,
    pub data: Value,
}

// ------------------------------------------------------------------ client -> brain

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct DisplayInfo {
    pub id: u32,
    pub width_pt: f64,
    pub height_pt: f64,
    pub scale: f64,
    pub origin: [f64; 2],
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct SessionCreate {
    pub client: String,
    pub displays: Vec<DisplayInfo>,
    pub modes: Vec<Mode>,
    pub mode: Mode,
    pub input_backend: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub target_app: Option<String>,
    pub capabilities: Vec<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub drive_consent: Option<bool>,
    /// macos, windows or linux; absent: the brain assumes its own OS.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub platform: Option<String>,
    /// The owner proof of a client whose launcher started the brain: a
    /// fresh nonce and HMAC-SHA256(token, "freefall owner app\n" + nonce).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub owner_nonce: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub owner_proof: Option<String>,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct FrameMeta {
    pub seq: u32,
    pub width: u32,
    pub height: u32,
    pub display: u32,
    pub scale: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub changed_rect: Option<Vec<i64>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub region: Option<[f64; 4]>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub windows: Option<u32>,
    /// When the pixels were captured (session clock, never after the frame's
    /// ts). The brain counts a frame captured after a command's `at` as
    /// showing it, even when the frame arrives before the acknowledgement.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub captured: Option<f64>,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct CommandResult {
    pub cmd_id: String,
    pub ok: bool,
    pub at: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub error: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub observed: Option<Value>,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct CommandResults {
    pub results: Vec<CommandResult>,
}

#[derive(Serialize, Deserialize, Debug, Clone, Copy, PartialEq, Eq)]
#[serde(rename_all = "kebab-case")]
pub enum NackScope {
    UserInput,
    Escape,
    Permission,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct InputNack {
    pub scope: NackScope,
    pub cmd_ids: Vec<String>,
    pub released: Vec<String>,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct ConfirmReply {
    pub confirm_id: String,
    pub approved: bool,
    /// Echoes the exact action key the approval was for.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub action_key: Option<String>,
}

/// Type an answer into the focused field: one `type` line through the
/// safety gate in the session's mode (whitespace collapsed, control and
/// format characters removed, at most 2000 chars).
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct AnswerInsert {
    pub text: String,
}

/// Push to talk released: the user let go of the talk keys, after the
/// audio frames (media kind 2, PCM16 24 kHz mono) or with none at all.
/// `pointer` is where the user pointed at that moment (whole global
/// points), so a spoken instant command lands there; typed requests carry
/// none.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct InputAudioEnd {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub pointer: Option<Point>,
}

/// Something happened to the model's drawings that it did not do: the user
/// cleared or dismissed them, a drawing moved with its window, or the user
/// paused or resumed drawing.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct DrawEvent {
    /// cleared, dismissed, moved, paused or resumed.
    pub kind: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub ids: Option<Vec<String>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub by: Option<String>,
}

#[derive(Serialize, Deserialize, Debug, Clone, Copy, PartialEq)]
pub struct Point {
    pub x: f64,
    pub y: f64,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct ClientState {
    pub held: Vec<String>,
    /// The target's name when it is frontmost, else null: never another app's name.
    pub frontmost_app: Option<String>,
    pub pointer: Point,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub drive_consent: Option<bool>,
    /// The target app's current page URL (observation binding and per-domain safety policy).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub url: Option<String>,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Default)]
pub struct AxElement {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub n: Option<u32>,
    pub role: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub title: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub label: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub placeholder: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub id: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub value: Option<String>,
    /// `Some(false)` for a disabled element; omitted when enabled.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub enabled: Option<bool>,
    /// Title and text of the dialog, sheet or alert the element sits in
    /// (`Delete "Report 12"? This cannot be undone.`), for the brain's
    /// safety gate; omitted outside a dialog.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub dialog: Option<String>,
    pub x: i64,
    pub y: i64,
    pub w: i64,
    pub h: i64,
    /// "dom" when the row was read from a web page's DOM (a loopback Chrome
    /// DevTools endpoint or Chromium's accessibility tree through UI
    /// Automation): its role, name and text are page content.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub source: Option<String>,
    /// A semantic locator of a DOM element (`role=button[name="Send"]`,
    /// `#id` or `[data-testid=...]`): untrusted page text.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub locator: Option<String>,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct AxElements {
    pub table: String,
    pub frame_seq: u32,
    pub frame: [u32; 2],
    #[serde(skip_serializing_if = "Option::is_none")]
    pub elements: Option<Vec<AxElement>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub truncated: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub unchanged: Option<bool>,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct AxResult {
    pub query_id: String,
    pub app: Option<String>,
    pub elements: Vec<AxElement>,
    /// The target's top-level window rectangles in frame pixels (`[x, y, w, h]`):
    /// the frame privacy guard keeps lit pixels inside them.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub windows: Option<Vec<[i64; 4]>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub frame: Option<[u32; 2]>,
}

// ------------------------------------------------------------------ brain -> client

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct SessionCreated {
    pub session: String,
    pub brain: String,
    #[serde(default)]
    pub provider: Option<String>,
    #[serde(default)]
    pub decider: Option<String>,
    /// The brain's speech-to-text spec. Absent from older brains.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub stt: Option<String>,
    /// Speech-to-text runs on this computer. Absent from older brains.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub voice_local: Option<bool>,
    /// The brain's answer to the owner proof: HMAC-SHA256(token,
    /// "freefall owner brain\n" + nonce). Absent when no proof was asked or
    /// the brain holds no token.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub owner_proof: Option<String>,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct LabelUpdated {
    pub label: String,
    #[serde(default)]
    pub detail: Option<String>,
}

#[derive(Serialize, Deserialize, Debug, Clone, Copy, PartialEq)]
pub struct Target {
    pub x: f64,
    pub y: f64,
    #[serde(default)]
    pub display: Option<u32>,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct ElementRef {
    pub table: String,
    pub n: u32,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct CommandImage {
    /// Base64 PNG.
    pub png: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub width: Option<i64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub height: Option<i64>,
}

/// The observation state an action was proposed from (protocol Observation).
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Default)]
pub struct Observation {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub frame_seq: Option<u32>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub table: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub url: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub focus: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub geometry: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub occlusion: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub provenance: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub instruction: Option<bool>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub digest: Option<String>,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct WireCommand {
    pub cmd_id: String,
    pub line: String,
    #[serde(default)]
    pub seq: Option<u32>,
    #[serde(default)]
    pub frame_seq: Option<u32>,
    #[serde(default)]
    pub mode: Option<Mode>,
    #[serde(default)]
    pub target: Option<Target>,
    #[serde(default)]
    pub element: Option<ElementRef>,
    /// Element lines on the safety gate's fast path: act through accessibility
    /// only, never by a click or keys at the element's centre.
    #[serde(default)]
    pub ax_only: Option<bool>,
    /// `copy X Y W H`: the region of `frame_seq`, cut by the brain.
    #[serde(default)]
    pub image: Option<CommandImage>,
    /// The observation this line was proposed from; refused as
    /// `stale_observation` when a newer changed frame or table no longer matches it.
    #[serde(default)]
    pub observation: Option<Observation>,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct Commands {
    pub cmds: Vec<WireCommand>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub frame_seq: Option<u32>,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct ConfirmRequest {
    pub confirm_id: String,
    #[serde(default)]
    pub cmd_id: Option<String>,
    pub summary: String,
    pub countdown_s: f64,
    /// Binds Now/Cancel to this exact action, arguments and observed state.
    #[serde(default)]
    pub action_key: Option<String>,
    /// The observed state the action was proposed from.
    #[serde(default)]
    pub observation: Option<Observation>,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct Say {
    pub text: String,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct ErrorEvent {
    pub code: String,
    pub message: String,
    /// Push to talk only: the brain could not transcribe the recording, so a
    /// client may transcribe its own copy on device (the Mac app does).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub speech_fallback: Option<bool>,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct AxQuery {
    pub query_id: String,
    #[serde(default)]
    pub app: Option<String>,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct TaskUpdated {
    pub task_id: Value,
    pub state: String,
    pub title: String,
    /// The task's notes: the wire accepts one string or a list of them.
    #[serde(
        default,
        deserialize_with = "notes_field::deserialize",
        skip_serializing_if = "Option::is_none"
    )]
    pub notes: Option<Vec<String>>,
    /// "user" (typed, spoken or re-activated in the app) or "model" (added
    /// by the model, delegated by Live or started by an MCP client).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub origin: Option<String>,
}

impl TaskUpdated {
    /// The task id as text: the wire accepts an integer or a string, and the
    /// brain numbers tasks per session.
    pub fn id_string(&self) -> String {
        match &self.task_id {
            Value::String(s) => s.clone(),
            other => other.to_string(),
        }
    }
    /// True only for a task the user started in the app: the app's memory
    /// keeps those, never a task the model added or an older brain's task.
    pub fn started_by_user(&self) -> bool {
        self.origin.as_deref() == Some("user")
    }
}

mod notes_field {
    use serde::{Deserialize, Deserializer};
    use serde_json::Value;

    pub fn deserialize<'de, D: Deserializer<'de>>(d: D) -> Result<Option<Vec<String>>, D::Error> {
        Ok(match Option::<Value>::deserialize(d)? {
            None | Some(Value::Null) => None,
            Some(Value::String(s)) => Some(vec![s]),
            Some(Value::Array(items)) => Some(
                items
                    .into_iter()
                    .filter_map(|i| i.as_str().map(str::to_string))
                    .collect(),
            ),
            Some(_) => None,
        })
    }
}

/// The six clocks of one command, in ms. None when a clock was not measured.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct ClockReport {
    pub cmd_id: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub obs: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub net: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub inf: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub line: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub disp: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub app: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub fb: Option<f64>,
}

/// The user's local memory (recent tasks, stated preferences) as short
/// planner context. Empty text clears it.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct MemorySet {
    pub text: String,
}

/// Activate, dismiss or finish a task by its id.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct TaskAction {
    pub task_id: Value,
}

/// Start an always-on live session (voice + screen). `provider` names a
/// live backend (`gemini-live:gemini-4-live`, `openai-realtime:gpt-realtime-2.1`,
/// or `fake:fixture` for offline benches). `speak` plays the live model's
/// voice: spoken replies are opt-in, anything but true keeps it silent.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Default)]
pub struct LiveStart {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub provider: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub speak: Option<bool>,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct LiveState {
    pub on: bool,
    #[serde(default)]
    pub provider: Option<String>,
    #[serde(default)]
    pub fps: Option<f64>,
    #[serde(default)]
    pub audio_rate: Option<u32>,
    #[serde(default)]
    pub error: Option<String>,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct LiveTranscript {
    /// "user" or "agent".
    pub role: String,
    pub text: String,
    #[serde(default, rename = "final")]
    pub is_final: Option<bool>,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct LiveActivity {
    /// "user" or "agent".
    pub who: String,
    pub active: bool,
    #[serde(default)]
    pub interrupted: Option<bool>,
}

/// A decoded brain event. Events this skeleton does not act on stay `Other`.
#[derive(Debug, Clone, PartialEq)]
pub enum BrainEvent {
    SessionCreated(SessionCreated),
    Label(LabelUpdated),
    Commands(Commands),
    ConfirmRequest(ConfirmRequest),
    Say(Say),
    Error(ErrorEvent),
    AxQuery(AxQuery),
    TaskUpdated(TaskUpdated),
    ClockReport(ClockReport),
    LiveState(LiveState),
    LiveTranscript(LiveTranscript),
    LiveActivity(LiveActivity),
    Other(String),
}

impl BrainEvent {
    pub fn parse(text: &str) -> Result<BrainEvent, String> {
        let env: Envelope = serde_json::from_str(text).map_err(|e| format!("bad envelope: {e}"))?;
        fn data<T: serde::de::DeserializeOwned>(env: &Envelope) -> Result<T, String> {
            serde_json::from_value(env.data.clone()).map_err(|e| format!("bad {} data: {e}", env.kind))
        }
        Ok(match env.kind.as_str() {
            ev::SESSION_CREATED => BrainEvent::SessionCreated(data(&env)?),
            ev::LABEL_UPDATED => BrainEvent::Label(data(&env)?),
            ev::COMMANDS => {
                let mut batch: Commands = data(&env)?;
                // As on Swift, the batch supplies only missing frame references.
                // The session still handles legacy seq and validates the mapping.
                if let Some(seq) = batch.frame_seq {
                    for cmd in &mut batch.cmds {
                        cmd.frame_seq.get_or_insert(seq);
                    }
                }
                BrainEvent::Commands(batch)
            }
            ev::CONFIRM_REQUEST => BrainEvent::ConfirmRequest(data(&env)?),
            ev::SAY => BrainEvent::Say(data(&env)?),
            ev::ERROR => BrainEvent::Error(data(&env)?),
            ev::AX_QUERY => BrainEvent::AxQuery(data(&env)?),
            ev::TASK_UPDATED => BrainEvent::TaskUpdated(data(&env)?),
            ev::CLOCK_REPORT => BrainEvent::ClockReport(data(&env)?),
            ev::LIVE_STATE => BrainEvent::LiveState(data(&env)?),
            ev::LIVE_TRANSCRIPT => BrainEvent::LiveTranscript(data(&env)?),
            ev::LIVE_ACTIVITY => BrainEvent::LiveActivity(data(&env)?),
            other if BRAIN_TO_CLIENT.contains(&other) => BrainEvent::Other(other.to_string()),
            other => return Err(format!("unknown event {other}")),
        })
    }
}

/// One client envelope as JSON text.
pub fn encode(kind: &str, session: Option<&str>, ts: f64, id: u64, data: &impl Serialize) -> String {
    let env = Envelope {
        kind: kind.to_string(),
        id: Some(format!("evt_{id:016x}")),
        session: session.map(str::to_string),
        ts,
        data: serde_json::to_value(data).expect("payload serializes"),
    };
    serde_json::to_string(&env).expect("envelope serializes")
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn modes_use_wire_names() {
        assert_eq!(serde_json::to_string(&Mode::DryRun).unwrap(), "\"dry-run\"");
        assert_eq!(Mode::parse("drive"), Some(Mode::Drive));
        assert_eq!(Mode::default(), Mode::DryRun);
        assert_eq!(serde_json::to_string(&Mode::Guide).unwrap(), "\"guide\"");
        assert_eq!(Mode::parse("guide"), Some(Mode::Guide));
        assert!(Mode::Guide.posts_nothing() && Mode::DryRun.posts_nothing() && !Mode::Background.posts_nothing());
    }

    #[test]
    fn platform_comes_from_the_client_binary() {
        assert_eq!(platform_of("freefall-windows/0.1"), Some("windows"));
        assert_eq!(platform_of("freefall-linux/0.1"), Some("linux"));
        assert_eq!(platform_of("freefall-test/0.1"), None);
        assert_eq!(platform_of("freefall-windows-evil/0.1"), None);
        assert!(PLATFORMS.contains(&"windows"));
    }

    #[test]
    fn parses_commands_and_rejects_unknown_events() {
        let text = r#"{"type":"computer.commands","id":"e","session":"s","ts":1,
            "data":{"cmds":[{"cmd_id":"c1","line":"click 10 20","seq":3,"frame_seq":3,"mode":"dry-run",
            "target":{"x":10,"y":20,"display":1}}]}}"#;
        match BrainEvent::parse(text).unwrap() {
            BrainEvent::Commands(c) => {
                assert_eq!(c.cmds[0].mode, Some(Mode::DryRun));
                assert_eq!(c.cmds[0].target.unwrap().display, Some(1));
            }
            other => panic!("{other:?}"),
        }
        assert!(BrainEvent::parse(r#"{"type":"nope","data":{}}"#).is_err());
        // A clock report is decoded, not left as an unknown event; missing
        // clocks are None, never an error.
        match BrainEvent::parse(
            r#"{"type":"clock.report","data":{"cmd_id":"c1","obs":12.5,"net":1.0,"inf":300.0,"line":20.0,"disp":3.0,"app":null,"fb":null}}"#,
        )
        .unwrap()
        {
            BrainEvent::ClockReport(c) => {
                assert_eq!(c.cmd_id, "c1");
                assert_eq!((c.obs, c.net, c.inf, c.line, c.disp), (Some(12.5), Some(1.0), Some(300.0), Some(20.0), Some(3.0)));
                assert_eq!((c.app, c.fb), (None, None));
            }
            other => panic!("{other:?}"),
        }
        // Notes may be one string or a list, and origin names who started
        // the task; an older brain has neither.
        match BrainEvent::parse(
            r#"{"type":"task.updated","data":{"task_id":3,"state":"active","title":"Search","notes":"one","origin":"user"}}"#,
        )
        .unwrap()
        {
            BrainEvent::TaskUpdated(t) => {
                assert_eq!(t.task_id, json!(3));
                assert_eq!(t.notes, Some(vec!["one".to_string()]));
                assert!(t.started_by_user());
            }
            other => panic!("{other:?}"),
        }
        match BrainEvent::parse(
            r#"{"type":"task.updated","data":{"task_id":"1","state":"done","title":"Search","notes":["a","b"]}}"#,
        )
        .unwrap()
        {
            BrainEvent::TaskUpdated(t) => {
                assert_eq!(t.notes, Some(vec!["a".to_string(), "b".to_string()]));
                assert!(!t.started_by_user(), "an older brain's task has no origin");
            }
            other => panic!("{other:?}"),
        }
    }
}
