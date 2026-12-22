//! One client session with the brain: send frames and element tables, run the
//! brain's commands through the mode gate, answer confirmations and queries.
//!
//! Defaults are the safe ones: dry-run mode (plan, post nothing), full-screen
//! capture unless the user picks Private mode, confirmations denied by a
//! client without UI, Esc twice stops everything.

use std::collections::{HashMap, VecDeque};
use std::time::{Duration, Instant};

use serde::Serialize;
use serde_json::{Value, json};

use crate::backend::{AxAction, Backends, Change, Companion, CompanionState, GuidePointer, OverlayEvent, OverlayView};
use crate::clipboard;
use crate::draw::{self, DrawBoard, DrawItem, DrawPlacement, DrawShape, DrawSpec, Rect};
use crate::lines::{self, Line};
use crate::media::{self, MediaKind};
use crate::owner;
use crate::plan::{self, Mapping, PointerSpeed};
use crate::privacy::{self, CaptureScope, FrameGuard, OcrLine, TargetBinding};
use crate::protocol::*;
use crate::safety::{self, ConfirmPolicy, Decision, InputArbiter, UserEvent, UserEventKind};
use crate::transport::{Incoming, Transport};
use crate::voice;

#[derive(Debug, Clone)]
pub struct ClientConfig {
    /// `client` in session.create, e.g. "freefall-windows/0.2".
    pub client_name: String,
    pub mode: Mode,
    pub scope: CaptureScope,
    pub drive_consent: bool,
    pub confirm: ConfirmPolicy,
    /// How long `ConfirmPolicy::Ask` waits for Now or Cancel (1-10 s): the
    /// brain's own countdown is capped by it (Settings).
    pub confirm_countdown: f64,
    /// How fast the agent's pointer moves in Drive mode.
    pub pointer_speed: PointerSpeed,
    /// Drawing on screen (Settings: "Let Freefall draw on my screen"). On by
    /// default; off refuses drawing lines with `draw_paused`.
    pub drawings: bool,
    /// The drawing layer reaches the model's frames (`draw.visible`, full
    /// screen only; never in Private mode).
    pub drawings_visible: bool,
    /// `platform` in session.create (macos, windows, linux): the brain plans
    /// ctrl shortcuts on Windows and Linux. From the client name by default.
    pub platform: Option<String>,
    /// Also speak replies (`say` lines, Settings): off by default.
    pub voice: bool,
    /// The reply voice: "system" (on this PC) or "openai" (cloud).
    pub voice_engine: String,
    /// The chosen voice name: empty = the engine's default.
    pub voice_name: String,
    /// The chosen microphone name: empty = the system default.
    pub microphone: String,
    /// Local screen OCR (Settings), off by default. When on, the OS's own OCR
    /// engine (Windows.Media.Ocr, Vision) reads screen text into an element
    /// table when the accessibility table is empty and in full-screen sessions.
    /// Nothing is sent to a cloud OCR service.
    pub ocr: bool,
    /// Draw numbered Set-of-Mark markers on the copy of the screenshot sent to
    /// the model (Settings), off by default: each accessibility or OCR
    /// element's table number is drawn on its copy, never on the screen.
    pub set_of_mark: bool,
    /// The token the launcher started the brain with. Set: `start` sends
    /// the owner proof and fails unless the brain proves the same token, so
    /// nothing is captured for a program that only holds the port.
    pub owner_token: Option<String>,
}

impl ClientConfig {
    pub fn new(client_name: &str) -> Self {
        ClientConfig {
            client_name: client_name.to_string(),
            mode: Mode::DryRun,
            scope: CaptureScope::FullScreen { display: 1 },
            drive_consent: false,
            confirm: ConfirmPolicy::Deny,
            confirm_countdown: 10.0,
            pointer_speed: PointerSpeed::Normal,
            drawings: true,
            drawings_visible: true,
            platform: platform_of(client_name).map(str::to_string),
            voice: false,
            voice_engine: "system".into(),
            voice_name: String::new(),
            microphone: String::new(),
            ocr: false,
            set_of_mark: false,
            owner_token: None,
        }
    }
}

/// A confirmation waiting for the page: Now approves it, Cancel or the end of
/// the countdown denies it.
#[derive(Debug, Clone, PartialEq)]
pub struct PendingConfirm {
    pub confirm_id: String,
    pub summary: String,
    /// Seconds it waits: the brain's countdown, capped by Settings.
    pub countdown_s: f64,
    /// Session time it arrived.
    pub at: f64,
    /// Exact action and observed state the Now/Cancel approval is bound to.
    pub action_key: Option<String>,
    pub observation: Option<Observation>,
}

impl PendingConfirm {
    pub fn remaining(&self, now: f64) -> f64 {
        (self.at + self.countdown_s - now).max(0.0)
    }
}

/// What `client.state` last sent: the same state is not sent again.
type StateKey = (Vec<String>, Option<String>, i64, i64, Option<bool>, Option<String>);

/// `start` with an owner token, when the brain did not prove it holds it.
pub const NOT_OURS: &str = "brain not verified: the program at the brain's address did not prove it is the brain \
     this launch started, so nothing was sent. Another program may hold the port; close Freefall and start it again";

/// The brain's close reason when it serves only the app that started it
/// (in the brain's server/__init__.py).
const OWNER_ONLY_REASON: &str = "serves only the app that started it";

/// Said instead of a bare close when another Freefall's brain holds the port.
pub const ANOTHER_FREEFALL: &str = "another Freefall is running, and its brain serves only the Freefall that started it, \
     so this run sent nothing. Close that Freefall first (on Windows, the \"Freefall brain\" window on the taskbar), \
     then start Freefall again";

fn closed(reason: Option<String>) -> String {
    match reason {
        Some(r) => format!("brain closed the session: {r}"),
        None => "brain closed the session".into(),
    }
}

/// A session refused because another Freefall started the brain gets the
/// plain words; any other error stays as it is.
fn another_freefall(error: String) -> String {
    if error.contains(OWNER_ONLY_REASON) {
        ANOTHER_FREEFALL.into()
    } else {
        error
    }
}

/// Drains the user's input since the last call (the OS monitor).
pub type UserMonitor = Box<dyn FnMut() -> Vec<UserEvent>>;

const KEEP_FRAMES: usize = 16;
const KEEP_TABLES: usize = 8;
/// The most memory text the brain accepts (Unicode scalars, as Python counts).
pub const MAX_MEMORY_CHARS: usize = 2000;
/// How often screen frames go to the Live model while it is on.
const LIVE_FRAME_S: f64 = 0.25;
/// The last live transcripts kept for the tray and tests.
const KEEP_LIVE_LINES: usize = 40;

/// One element table the brain was sent: its elements in the pixels of the
/// frame `seq` (size `frame`), for the bound `target`. Draw lines with `#N`
/// name it.
struct ElementTable {
    name: String,
    elements: Vec<AxElement>,
    seq: u32,
    frame: [u32; 2],
    /// The bound target for an accessibility table or a Private-mode OCR
    /// table; None for an OCR-only table on the whole screen.
    target: Option<TargetBinding>,
}

const POINTER_REFUSAL_HINT: &str =
    "Background pointer input refused. Check that the requested point is inside the target window and unobstructed.";
const KEYBOARD_REFUSAL_HINT: &str = "Background keyboard/text input refused. Check that the target window is still open and the intended field is selected.";

struct InputRefusal {
    cmd_id: String,
    hint: &'static str,
}

/// Only attribute refusals when the plan identifies exactly one input family.
fn refusal_hint(events: &[plan::PlannedEvent]) -> Option<&'static str> {
    let (mut pointer, mut keys) = (false, false);
    for e in events {
        match e {
            plan::PlannedEvent::MouseMove { .. }
            | plan::PlannedEvent::MouseDown { .. }
            | plan::PlannedEvent::MouseUp { .. }
            | plan::PlannedEvent::Scroll { .. } => pointer = true,
            plan::PlannedEvent::KeyDown { .. }
            | plan::PlannedEvent::KeyUp { .. }
            | plan::PlannedEvent::Unicode { .. } => keys = true,
            plan::PlannedEvent::Sleep { .. } => {}
        }
    }
    match (pointer, keys) {
        (true, false) => Some(POINTER_REFUSAL_HINT),
        (false, true) => Some(KEYBOARD_REFUSAL_HINT),
        _ => None,
    }
}

pub struct Client<T: Transport> {
    pub cfg: ClientConfig,
    t: T,
    b: Backends,
    started: Instant,
    ids: u64,
    pub session: Option<String>,
    seq: u32,
    frames: VecDeque<(u32, Mapping)>,
    guard: FrameGuard,
    tables: VecDeque<ElementTable>,
    last_table: Option<(Vec<AxElement>, [u32; 2])>,
    table_serial: u32,
    arbiter: InputArbiter,
    /// Commands not finished yet, the running one first.
    queue: VecDeque<WireCommand>,
    /// When the `wait` at the front of the queue is over.
    wake: Option<Instant>,
    /// Results not sent yet.
    finished: Vec<CommandResult>,
    stopped: bool,
    /// Background `press control+a` selected the whole focused field: the next
    /// `type` replaces it through accessibility (never as an append).
    selected_all: Option<TargetBinding>,
    /// The confirmation the page is showing, if one waits for Now or Cancel.
    pending: Option<PendingConfirm>,
    /// Drawings on screen (the overlay shows them), Guide's pointer, the
    /// companion's status, and an Insert waiting for its `type` line.
    board: DrawBoard,
    pointer: Option<GuidePointer>,
    companion: Companion,
    insert_pending: bool,
    overlay_error: Option<String>,
    /// What `client.state` last sent.
    last_state: Option<StateKey>,
    /// The OS user-input monitor (low-level hooks on Windows), polled between
    /// brain messages and before every command, so takeover and Esc twice
    /// fire while a batch runs.
    monitor: Option<UserMonitor>,
    /// Local-only notes (never sent to the brain or a model).
    pub log: Vec<String>,
    pub said: Vec<String>,
    pub labels: Vec<String>,
    pub results: Vec<CommandResult>,
    /// Push to talk: the talk keys are held and the microphone is capturing.
    talking: bool,
    /// Sequence number of the audio frames sent.
    audio_seq: u32,
    /// A voice problem the tray status has not shown yet (silence, a busy
    /// microphone, a missing key, a missing model, ...).
    voice_note: Option<String>,
    /// Live: requested or on. While on, the microphone streams continuously
    /// (no `input.audio.end`) and changed screen frames go to the model.
    live: bool,
    /// The brain confirmed the live session (`live.state` on).
    live_on: bool,
    /// The provider spec this live session asked for.
    live_provider: String,
    /// The live preview line: "Starting", "gemini-4-live · 1 fps", or the
    /// brain's error. None when Live is off.
    live_detail: Option<String>,
    /// Why the brain ended the live session (`live.state` on=false error).
    live_error: Option<String>,
    /// When the last live screen frame was sent.
    live_frame_at: Option<Instant>,
    /// User and agent transcripts from the live model (newest last).
    pub live_transcripts: Vec<LiveTranscript>,
    /// Local Windows diagnostics, kept separate from the session log and wire results.
    refusals: Vec<InputRefusal>,
    /// The user's clipboard saved before Freefall's first `copy` or Insert
    /// in this task; restored on task end or stop.
    clipboard_saved: Option<clipboard::SavedClipboard>,
    /// Newest frame seq whose pixels changed: observation binding refuses a
    /// command proposed before a changed frame arrived.
    last_changed_seq: u32,
    /// The observation frame of the last accepted command in this batch: a
    /// later command of the same batch may see frames its own earlier action
    /// produced without being stale.
    accepted_obs_frame: Option<u32>,
    /// Commands executing now (for diagnostics and reconciliation).
    inflight: Vec<String>,
}

impl<T: Transport> Client<T> {
    pub fn new(cfg: ClientConfig, t: T, mut b: Backends) -> Self {
        b.input.set_pointer_speed(cfg.pointer_speed);
        // Spoken replies are off by default: the engine still learns the
        // choice, so "Play a test reply" can speak before they are turned on.
        b.speech.configure(cfg.voice, &cfg.voice_engine, &cfg.voice_name);
        let guard = FrameGuard::new(&cfg.scope);
        Client {
            cfg,
            t,
            b,
            started: Instant::now(),
            ids: 0,
            session: None,
            seq: 0,
            frames: VecDeque::new(),
            guard,
            tables: VecDeque::new(),
            last_table: None,
            table_serial: 0,
            arbiter: InputArbiter::new(),
            queue: VecDeque::new(),
            wake: None,
            finished: Vec::new(),
            stopped: false,
            selected_all: None,
            pending: None,
            board: DrawBoard::new(),
            pointer: None,
            companion: Companion::default(),
            insert_pending: false,
            overlay_error: None,
            last_state: None,
            monitor: None,
            log: Vec::new(),
            said: Vec::new(),
            labels: Vec::new(),
            results: Vec::new(),
            talking: false,
            audio_seq: 0,
            voice_note: None,
            live: false,
            live_on: false,
            live_provider: String::new(),
            live_detail: None,
            live_error: None,
            live_frame_at: None,
            live_transcripts: Vec::new(),
            refusals: Vec::new(),
            clipboard_saved: None,
            last_changed_seq: 0,
            accepted_obs_frame: None,
            inflight: Vec::new(),
        }
    }

    pub fn now(&self) -> f64 {
        self.started.elapsed().as_secs_f64()
    }

    pub fn stopped(&self) -> bool {
        self.stopped
    }

    /// Why sharing stopped (Private mode: the selected app is gone, changed
    /// owner or was excluded), or None while it is fine.
    pub fn capture_stopped(&self) -> Option<&str> {
        self.guard.tripped()
    }

    fn send(&mut self, kind: &str, data: &impl Serialize) -> Result<(), String> {
        self.ids += 1;
        let text = encode(kind, self.session.as_deref(), self.now(), self.ids, data);
        self.t.send_text(text)
    }

    fn binding(&self) -> Option<TargetBinding> {
        self.cfg.scope.binding()
    }

    /// Send `session.create` and wait for `session.created`.
    pub fn start(&mut self, timeout: Duration) -> Result<SessionCreated, String> {
        let mut modes = vec![Mode::DryRun];
        if self.cfg.mode != Mode::DryRun {
            modes.push(self.cfg.mode);
        }
        let target_app = match &self.cfg.scope {
            CaptureScope::Private { name, .. } => Some(name.clone()),
            CaptureScope::FullScreen { .. } => None,
        };
        let mut capabilities = vec![CAPABILITIES[0].to_string()];
        if target_app.is_some() {
            capabilities.push(CAPABILITIES[1].to_string()); // element tables need a bound target
        }
        capabilities.push(CAPABILITIES[2].to_string()); // drawings on the overlay
        if self.b.speech.available() {
            capabilities.push(CAPABILITIES[3].to_string()); // spoken replies
        }
        if self.b.audio.available() && self.b.audio_out.available() {
            capabilities.push(CAPABILITIES[4].to_string()); // Live voice and screen
        }
        if self.cfg.drawings_visible && matches!(self.cfg.scope, CaptureScope::FullScreen { .. }) {
            // The drawing layer reaches the model's frames (full screen only,
            // never Private); the overlay excludes itself from capture otherwise.
            capabilities.push(CAP_DRAW_VISIBLE.to_string());
        }
        if self.cfg.ocr && self.b.ocr.available() {
            // Local screen OCR (the OS's own engine): element tables from
            // screen text when accessibility is empty and in full-screen
            // sessions. Checked every frame before use.
            capabilities.push(CAP_OCR.to_string());
        }
        // The brain uses the first display until the frame metadata arrives:
        // the picked display goes first.
        let mut displays = self.b.capture.displays();
        if self.cfg.platform.as_deref() == Some("windows") {
            let picked = self.cfg.scope.display();
            if let Some(index) = displays.iter().position(|d| d.id == picked) {
                displays[..=index].rotate_right(1);
            }
        }
        let mut create = SessionCreate {
            client: self.cfg.client_name.clone(),
            displays,
            modes,
            mode: self.cfg.mode,
            input_backend: if self.cfg.mode.posts_nothing() {
                "dry-run".into()
            } else {
                self.b.input.name().into()
            },
            target_app,
            capabilities,
            drive_consent: (self.cfg.mode == Mode::Drive).then_some(self.cfg.drive_consent),
            platform: self.cfg.platform.clone(),
            owner_nonce: None,
            owner_proof: None,
        };
        let mut expected = None;
        if let Some(token) = &self.cfg.owner_token {
            let nonce = owner::random_hex()?;
            create.owner_proof = Some(owner::proof(token, owner::Role::App, &nonce));
            expected = Some(owner::proof(token, owner::Role::Brain, &nonce));
            create.owner_nonce = Some(nonce);
        }
        self.send(ev::SESSION_CREATE, &create)?;
        let deadline = Instant::now() + timeout;
        let Some(expected) = expected else {
            while Instant::now() < deadline {
                let event = self.pump(deadline - Instant::now()).map_err(another_freefall)?;
                if let Some(BrainEvent::SessionCreated(c)) = event {
                    return Ok(c);
                }
            }
            return Err("no session.created from the brain".into());
        };
        // Until the brain proves the token, nothing it sends is acted on:
        // only session.created is read and every other event is dropped (no
        // command runs, no element table or confirmation reply goes out), as
        // in the Mac app. A brain started with a token closes a session that
        // does not prove it; one that does not answer is no more ours.
        while Instant::now() < deadline {
            let text = match self.t.recv(deadline - Instant::now()) {
                Ok(None) | Ok(Some(Incoming::Binary(_))) => continue,
                Ok(Some(Incoming::Text(t))) => t,
                Ok(Some(Incoming::Closed)) => {
                    let why = closed(self.t.close_reason());
                    return Err(another_freefall(format!("{NOT_OURS} ({why})")));
                }
                Err(e) => return Err(format!("{NOT_OURS} ({e})")),
            };
            let Ok(BrainEvent::SessionCreated(c)) = BrainEvent::parse(&text) else {
                continue;
            };
            if !c.owner_proof.as_deref().is_some_and(|p| owner::matches(p, &expected)) {
                return Err(NOT_OURS.into());
            }
            self.handle(&BrainEvent::SessionCreated(c.clone()))?;
            return Ok(c);
        }
        Err(format!("{NOT_OURS} (no session.created from the brain)"))
    }

    pub fn send_text(&mut self, text: &str) -> Result<(), String> {
        self.send(ev::INPUT_TEXT_APPEND, &json!({ "text": text }))
    }

    /// Send a stored title from History: `replay: true` makes it a model
    /// task (the title may have been written by the model or Live), so the
    /// app never remembers it as the user's own task or preference.
    pub fn send_replay(&mut self, text: &str) -> Result<(), String> {
        self.send(ev::INPUT_TEXT_APPEND, &json!({ "text": text, "replay": true }))
    }

    /// The user's local memory as short planner context: the brain adds it
    /// to the planner prompt and keeps it out of run logs. Empty clears it
    /// (and the brain's earlier tasks of the session too).
    pub fn set_memory(&mut self, text: &str) -> Result<(), String> {
        let capped: String = text.chars().take(MAX_MEMORY_CHARS).collect();
        self.send(ev::MEMORY_SET, &MemorySet { text: capped })
    }

    /// Re-activate a task the brain knows (`task.activate`). Its origin is
    /// kept: a model-added task stays model.
    pub fn activate_task(&mut self, task_id: &Value) -> Result<(), String> {
        self.send(
            ev::TASK_ACTIVATE,
            &TaskAction {
                task_id: task_id.clone(),
            },
        )
    }

    /// Dismiss a task the brain knows (`task.dismiss`): it shows as stopped.
    pub fn dismiss_task(&mut self, task_id: &Value) -> Result<(), String> {
        self.send(
            ev::TASK_DISMISS,
            &TaskAction {
                task_id: task_id.clone(),
            },
        )
    }

    /// Push to talk: `held` is whether the talk keys are down now. On the
    /// rising edge the talk key silences any spoken reply and opens the
    /// microphone (Settings' choice, else the system default). While held,
    /// each captured chunk goes to the brain as media kind 2 (PCM16 24 kHz
    /// mono), trimmed to whole samples. On release the tail chunks go
    /// first, then `input.audio.end` carries the pointer where the user
    /// pointed at that moment (whole global points); typed requests never
    /// send one. A stopped session ignores the key. A microphone that
    /// cannot open is reported in `voice_note` and never ends the session:
    /// typed Ask keeps working.
    pub fn poll_talk(&mut self, held: bool) -> Result<(), String> {
        if !held {
            if self.talking {
                self.end_talk()?;
            }
            return Ok(());
        }
        if self.stopped {
            return Ok(());
        }
        if !self.talking {
            // The talk key silences Freefall at once.
            self.b.speech.stop();
            let device = Some(self.cfg.microphone.trim().to_string()).filter(|d| !d.is_empty());
            match self.b.audio.start(device.as_deref()) {
                Ok(()) => {
                    self.talking = true;
                    self.voice_note = None;
                    self.companion.mic_level = 0.0;
                    self.companion.state = CompanionState::Listening;
                    self.companion.label = "Listening".into();
                    self.refresh_overlay();
                }
                Err(e) => {
                    self.talking = false;
                    let line = e.line().to_string();
                    self.log.push(format!("microphone: {line}"));
                    self.voice_note = Some(line.clone());
                    self.companion.state = CompanionState::Error;
                    self.companion.label = line;
                    self.refresh_overlay();
                    return Ok(());
                }
            }
        }
        match self.b.audio.poll() {
            Ok(chunks) => {
                for chunk in chunks {
                    if let Err(e) = self.send_audio_chunk(&chunk) {
                        // The connection failed part way: let go of the mic.
                        self.talking = false;
                        let _ = self.b.audio.stop();
                        self.companion.mic_level = 0.0;
                        return Err(e);
                    }
                }
            }
            Err(e) => {
                // Capture failed part way: end the input so the brain never
                // keeps the partial recording for the next talk, then say why.
                let line = e.line().to_string();
                self.end_talk()?;
                self.log.push(format!("microphone: {line}"));
                self.voice_note = Some(line.clone());
                self.companion.state = CompanionState::Error;
                self.companion.label = line;
                self.refresh_overlay();
            }
        }
        Ok(())
    }

    fn send_audio_chunk(&mut self, pcm: &[u8]) -> Result<(), String> {
        let even = pcm.len() - pcm.len() % 2;
        if even == 0 {
            return Ok(());
        }
        let ts = self.now();
        self.audio_seq += 1;
        let frame = media::encode(MediaKind::AudioIn, ts, self.audio_seq, &pcm[..even]);
        self.t.send_binary(frame)?;
        self.companion.mic_level = voice::audio_level(&pcm[..even]);
        self.refresh_overlay();
        Ok(())
    }

    /// Push to talk released: the last chunks go to the brain, then
    /// `input.audio.end` with the pointer at that moment, even when no
    /// audio was captured at all (the brain then says no speech was heard).
    fn end_talk(&mut self) -> Result<(), String> {
        self.talking = false;
        let tail = self.b.audio.stop();
        for chunk in tail {
            self.send_audio_chunk(&chunk)?;
        }
        // The rings fall silent when the microphone closes, even if the
        // last tail chunk was loud.
        self.companion.mic_level = 0.0;
        let pointer = self.b.desktop.pointer().map(|p| Point {
            x: p[0].round(),
            y: p[1].round(),
        });
        self.send(ev::INPUT_AUDIO_END, &InputAudioEnd { pointer })?;
        self.companion.state = CompanionState::Working;
        self.companion.label = "Thinking".into();
        self.refresh_overlay();
        Ok(())
    }

    /// Stop the microphone without ending the input (a stop or exit): the
    /// partial capture is dropped.
    fn stop_talk(&mut self) {
        if self.talking {
            self.talking = false;
            let _ = self.b.audio.stop();
            self.companion.mic_level = 0.0;
        }
    }

    /// True while the talk keys are held and the microphone is capturing.
    pub fn talking(&self) -> bool {
        self.talking
    }

    /// A voice problem the tray status has not shown yet (silence, a busy
    /// microphone, a missing key, a missing speech model, ...). Taken once.
    pub fn take_voice_note(&mut self) -> Option<String> {
        self.voice_note.take()
    }

    /// Live is requested or on: the microphone is open and screen frames go
    /// to the live model.
    pub fn live(&self) -> bool {
        self.live
    }

    /// The brain confirmed the live session (`live.state` on).
    pub fn live_on(&self) -> bool {
        self.live_on
    }

    /// The live preview line: "Starting", "<model> · <fps> fps", or why the
    /// live session ended early. None while Live is off.
    pub fn live_detail(&self) -> Option<&str> {
        self.live_detail.as_deref()
    }

    /// Why the brain ended Live (`live.state on=false` with an error), or
    /// None. Cleared by the next Live start or stop.
    pub fn live_error(&self) -> Option<&str> {
        self.live_error.as_deref()
    }

    /// Start the always-on live session. The microphone opens first: when it
    /// cannot, nothing is sent and the caller gets the reason. On success
    /// `live.start` carries the provider and whether the live model's voice
    /// is played (spoken replies are opt-in). Audio then streams
    /// continuously (media kind 2, no `input.audio.end`) and changed screen
    /// frames go up until `stop_live` or the brain ends it.
    pub fn start_live(&mut self, provider: &str) -> Result<(), String> {
        if self.live {
            return Ok(());
        }
        if self.stopped {
            return Err("the session is stopped".into());
        }
        let spec = provider.trim();
        if spec.is_empty() {
            return Err("invalid live provider".into());
        }
        let device = Some(self.cfg.microphone.trim().to_string()).filter(|d| !d.is_empty());
        if let Err(e) = self.b.audio.start(device.as_deref()) {
            let line = e.line().to_string();
            self.live = false;
            self.live_on = false;
            self.live_detail = None;
            self.live_error = None;
            self.log.push(format!("live microphone: {line}"));
            self.voice_note = Some(line.clone());
            self.companion.mic_level = 0.0;
            self.companion.state = CompanionState::Error;
            self.companion.label = line.clone();
            self.refresh_overlay();
            return Err(line);
        }
        self.live = true;
        self.live_on = false;
        self.live_provider = spec.to_string();
        self.live_detail = Some("Starting".into());
        self.live_error = None;
        self.live_frame_at = None;
        self.voice_note = None;
        self.companion.mic_level = 0.0;
        self.companion.state = CompanionState::Listening;
        self.companion.label = "Listening".into();
        self.refresh_overlay();
        let start = LiveStart {
            provider: Some(spec.to_string()),
            speak: Some(self.cfg.voice),
        };
        if let Err(e) = self.send(ev::LIVE_START, &start) {
            self.close_live();
            self.live = false;
            self.live_detail = None;
            return Err(e);
        }
        Ok(())
    }

    /// Stop Live (the tray toggle, a stop, or Esc twice): `live.stop` goes to
    /// the brain when asked, the microphone closes and queued voice is
    /// dropped. The brain's own `live.state on=false` ends it without a
    /// reply.
    pub fn stop_live(&mut self, notify: bool) {
        let active = self.live || self.live_on || self.b.audio.running();
        if notify && active {
            let _ = self.send(ev::LIVE_STOP, &json!({}));
        }
        self.close_live();
        self.live = false;
        self.live_on = false;
        self.live_detail = None;
        self.live_error = None;
    }

    /// Close the microphone and live voice playback, and show the companion
    /// idle unless a task is working.
    fn close_live(&mut self) {
        if self.b.audio.running() {
            let _ = self.b.audio.stop();
        }
        self.b.audio_out.stop();
        self.companion.mic_level = 0.0;
        if self.companion.state == CompanionState::Listening {
            self.companion.state = CompanionState::Idle;
            self.companion.label.clear();
        }
        self.refresh_overlay();
    }

    /// While Live is on: stream microphone chunks (media kind 2, never
    /// `input.audio.end`) and changed screen frames to the live model. A
    /// microphone failure part way closes Live, tells the brain
    /// (`live.stop`) and leaves the reason in `voice_note`; typed Ask keeps
    /// working.
    pub fn poll_live(&mut self) -> Result<(), String> {
        if !self.live {
            return Ok(());
        }
        match self.b.audio.poll() {
            Ok(chunks) => {
                for chunk in chunks {
                    if let Err(e) = self.send_audio_chunk(&chunk) {
                        self.close_live();
                        self.live = false;
                        self.live_on = false;
                        self.live_detail = None;
                        return Err(e);
                    }
                }
            }
            Err(e) => {
                let _ = self.send(ev::LIVE_STOP, &json!({}));
                let line = e.line().to_string();
                self.close_live();
                self.live = false;
                self.live_on = false;
                self.live_detail = None;
                self.live_error = None;
                self.log.push(format!("live microphone: {line}"));
                self.voice_note = Some(line.clone());
                self.companion.state = CompanionState::Error;
                self.companion.label = line;
                self.refresh_overlay();
                return Ok(());
            }
        }
        let due = self
            .live_frame_at
            .is_none_or(|t| t.elapsed().as_secs_f64() >= LIVE_FRAME_S);
        if self.live_on && due {
            self.live_frame_at = Some(Instant::now());
            if let Err(e) = self.capture_once() {
                // The live session stays up: the next frame may work.
                self.log.push(format!("live capture: {e}"));
            }
        }
        Ok(())
    }

    /// Speak one line now, whatever the spoken-replies setting: the setup
    /// page's "Play a test reply". Blank text is ignored.
    pub fn test_voice(&mut self, text: &str) {
        if !text.trim().is_empty() {
            self.b.speech.speak(text);
        }
    }

    /// Ask the brain to stop the task with this id (`task.finish`). The tray's
    /// Stop keeps the session open when it knows the active task, so the next
    /// request reuses the same backends; a task that has not become active yet
    /// is stopped by closing the session instead. A stop also lets go of
    /// whatever the agent holds and denies a confirmation still waiting
    /// (never left unanswered).
    pub fn finish_task(&mut self, task_id: &str) -> Result<(), String> {
        self.release_input();
        // A stop (the tray's Stop) silences Freefall and drops a capture
        // in progress, as Esc twice does.
        self.b.speech.stop();
        self.stop_talk();
        self.insert_pending = false;
        if self.pending.is_some() {
            self.answer_confirm(false)?;
        }
        self.send(ev::TASK_FINISH, &json!({ "task_id": task_id }))
    }

    /// Capture and send one frame if the scope allows it, then the target's
    /// element table (Private mode). Returns whether a frame was sent.
    /// The chosen display is re-read before every frame: when it is gone
    /// nothing is captured (never another display). In Private mode a target
    /// with no on-screen window or an excluded target stops sharing for good.
    pub fn capture_once(&mut self) -> Result<bool, String> {
        if self.stopped || self.guard.tripped().is_some() {
            return Ok(false);
        }
        // Live layout first (#748): bounds, windows and input must agree
        // with the OS right now, not with startup coordinates.
        self.b.capture.refresh();
        let display = self.cfg.scope.display();
        let Some(bounds) = self.b.capture.display_bounds(display) else {
            self.log.push(format!("no frame: display {display} is gone"));
            return Ok(false);
        };
        let windows = self.b.capture.windows();
        let excluded = self.b.capture.excluded();
        let plan = match privacy::plan_capture_excluding(&self.cfg.scope, bounds, &windows, &excluded) {
            Ok(p) => p,
            Err(privacy::Refusal::ExcludedTarget) => {
                self.guard.trip("the selected app is excluded from capture");
                self.log
                    .push("capture stopped: the selected app is excluded from capture".into());
                return Ok(false);
            }
            Err(why) => {
                if self.cfg.scope.binding().is_some() {
                    let line = match why {
                        privacy::Refusal::NoTargetWindow => "the selected app is no longer on screen",
                        privacy::Refusal::ExcludedTarget => "the selected app is excluded from capture",
                    };
                    self.guard.trip(line);
                    self.log.push(format!("capture stopped: {line}"));
                } else {
                    self.log.push(format!("no frame: {why:?}"));
                }
                return Ok(false);
            }
        };
        // Commands run in this same loop, so every input acknowledged so far
        // was posted before this instant and none during the grab.
        let captured = self.now();
        let frame = self.b.capture.grab(display, &plan)?;
        if !self.guard.allow(frame.owner, self.b.probe.as_ref()) {
            self.log
                .push(format!("capture stopped: {}", self.guard.tripped().unwrap_or("guard")));
            return Ok(false);
        }
        let changed = match frame.change {
            Change::Quiet => return Ok(false),
            Change::Send(rect) => rect,
        };
        self.seq += 1;
        let seq = self.seq;
        if seq == 1 || !changed.is_empty() {
            self.last_changed_seq = seq;
        }
        let size = [frame.width, frame.height];
        let target = self.binding();
        // Local screen OCR: only when the user turned it on and the OS engine
        // is there. Never a cloud service: the backend is the OS's own.
        let ocr_on = self.cfg.ocr && self.b.ocr.available();
        // Set-of-Mark markers change the copy sent to the model, so its table
        // is read first: the numbers drawn on the copy are exactly the ones
        // sent in the table. Without markers the table is read after the
        // frame goes out, as before.
        let marking = self.cfg.set_of_mark && self.b.markers.available() && (target.is_some() || ocr_on);
        let mut prebuilt = None;
        if marking {
            prebuilt = self.read_table(plan.region, size, &frame.jpeg, target, ocr_on);
        }
        let mut jpeg = frame.jpeg;
        if let Some((_, elements, _)) = &prebuilt {
            let marks: Vec<(u32, [i64; 4])> = elements
                .iter()
                .filter_map(|e| e.n.map(|n| (n, [e.x, e.y, e.w, e.h])))
                .collect();
            if !marks.is_empty() {
                match self.b.markers.draw(&jpeg, frame.width, frame.height, &marks) {
                    Ok(marked) if !marked.is_empty() => jpeg = marked,
                    Ok(_) => self.log.push("markers: no image returned".into()),
                    Err(e) => self.log.push(format!("markers: {e}")),
                }
            }
        }
        self.t
            .send_binary(media::encode(MediaKind::ScreenFrame, self.now(), seq, &jpeg))?;
        let private = plan.keep.is_some();
        let meta = FrameMeta {
            seq,
            width: frame.width,
            height: frame.height,
            display,
            scale: frame.width as f64 / plan.region[2],
            changed_rect: Some(changed),
            region: private.then_some(plan.region),
            windows: plan.windows,
            captured: Some(captured),
        };
        self.send(ev::FRAME_META, &meta)?;
        self.frames.push_back((
            seq,
            Mapping {
                region: plan.region,
                frame: size,
            },
        ));
        while self.frames.len() > KEEP_FRAMES {
            self.frames.pop_front();
        }
        let built = match prebuilt {
            Some(built) => Some(built),
            None => self.read_table(plan.region, size, &jpeg, target, ocr_on),
        };
        if let Some((table_target, elements, truncated)) = built {
            self.send_table_rows(table_target, seq, size, elements, truncated)?;
        }
        Ok(true)
    }

    /// The element table for this frame: the bound target's accessibility
    /// table, or the local OCR table when OCR is on and the accessibility
    /// table is empty (Private mode); full-screen sessions (no bound target)
    /// get an OCR-only table when OCR is on, never accessibility rows.
    /// Returns the table's target binding (None for OCR on the whole screen).
    fn read_table(
        &mut self,
        region: [f64; 4],
        size: [u32; 2],
        jpeg: &[u8],
        target: Option<TargetBinding>,
        ocr_on: bool,
    ) -> Option<(Option<TargetBinding>, Vec<AxElement>, bool)> {
        if let Some(binding) = target {
            let (elements, truncated) = match self.b.ax.tree(binding, region, size) {
                Ok(tree) => privacy::element_table(&tree, binding, size),
                Err(e) => {
                    self.log.push(format!("ax read: {e}"));
                    (Vec::new(), false)
                }
            };
            if elements.is_empty() && ocr_on {
                let mapping = Mapping { region, frame: size };
                let (rows, cut) = self.ocr_table(jpeg, size, &mapping, Some(binding));
                return Some((Some(binding), rows, cut));
            }
            return Some((Some(binding), elements, truncated));
        }
        if ocr_on {
            let mapping = Mapping { region, frame: size };
            let (rows, cut) = self.ocr_table(jpeg, size, &mapping, None);
            return Some((None, rows, cut));
        }
        None
    }

    /// Local OCR of this frame into the untrusted screen-text table. The
    /// image is recognised on this computer only and never sent anywhere.
    fn ocr_table(
        &mut self,
        jpeg: &[u8],
        size: [u32; 2],
        mapping: &Mapping,
        target: Option<TargetBinding>,
    ) -> (Vec<AxElement>, bool) {
        let lines = match self.b.ocr.recognize(jpeg, size[0], size[1]) {
            Ok(lines) => lines,
            Err(e) => {
                self.log.push(format!("ocr: {e}"));
                return (Vec::new(), false);
            }
        };
        let secure = self.secure_rects(&lines, mapping, target);
        privacy::ocr_elements(&lines, size, &secure)
    }

    /// Password-field frames in frame pixels, for dropping OCR lines read
    /// over one. Private mode reads only the bound target's fields; a
    /// full-screen session asks the desktop which app instance owns each
    /// line's global centre and reads that instance's fields once (cached for
    /// this frame). Only field frames are read, never a value, and no name
    /// leaves the client.
    fn secure_rects(&mut self, lines: &[OcrLine], mapping: &Mapping, target: Option<TargetBinding>) -> Vec<[f64; 4]> {
        let mut out: Vec<[f64; 4]> = Vec::new();
        if let Some(binding) = target {
            if let Ok(fields) = self.b.ax.secure_fields(binding) {
                out.extend(fields.iter().map(|f| mapping.frame_rect(*f)));
            }
            return out;
        }
        let mut seen: HashMap<TargetBinding, Vec<[f64; 4]>> = HashMap::new();
        for line in lines {
            let r = mapping.rect_to_global(line.rect);
            let centre = [r[0] + r[2] / 2.0, r[1] + r[3] / 2.0];
            let Some(binding) = self.b.desktop.target_at(centre) else {
                continue;
            };
            if let std::collections::hash_map::Entry::Vacant(slot) = seen.entry(binding) {
                let fields = self.b.ax.secure_fields(binding).unwrap_or_default();
                slot.insert(fields.iter().map(|f| mapping.frame_rect(*f)).collect());
            }
            let fields = &seen[&binding];
            if fields
                .iter()
                .any(|f| r[0] < f[0] + f[2] && f[0] < r[0] + r[2] && r[1] < f[1] + f[3] && f[1] < r[1] + r[3])
            {
                out.extend(fields.iter().copied());
            }
        }
        out
    }

    fn send_table_rows(
        &mut self,
        target: Option<TargetBinding>,
        seq: u32,
        size: [u32; 2],
        elements: Vec<AxElement>,
        truncated: bool,
    ) -> Result<(), String> {
        if self.last_table.as_ref() == Some(&(elements.clone(), size))
            && let Some(last) = self.tables.back()
            && last.target == target
        {
            let table = last.name.clone();
            return self.send(
                ev::AX_ELEMENTS,
                &AxElements {
                    table,
                    frame_seq: seq,
                    frame: size,
                    elements: None,
                    truncated: None,
                    unchanged: Some(true),
                },
            );
        }
        self.table_serial += 1;
        let table = format!("t{}", self.table_serial);
        self.tables.push_back(ElementTable {
            name: table.clone(),
            elements: elements.clone(),
            seq,
            frame: size,
            target,
        });
        while self.tables.len() > KEEP_TABLES {
            self.tables.pop_front();
        }
        self.last_table = Some((elements.clone(), size));
        self.send(
            ev::AX_ELEMENTS,
            &AxElements {
                table,
                frame_seq: seq,
                frame: size,
                elements: Some(elements),
                truncated: truncated.then_some(true),
                unchanged: None,
            },
        )
    }

    /// Receive and handle at most one message, and carry on after a `wait`
    /// that is over. Returns early when a `wait` ends before `timeout`.
    pub fn pump(&mut self, timeout: Duration) -> Result<Option<BrainEvent>, String> {
        // A confirmation whose countdown ran out is denied before anything else.
        self.expire_confirm()?;
        self.expire_overlay();
        self.poll_overlay()?;
        let left = |t: Instant| t.saturating_duration_since(Instant::now());
        let timeout = self.wake.map_or(timeout, |t| timeout.min(left(t)));
        let text = match self.t.recv(timeout)? {
            None => {
                // The overlay keeps animating between messages; a stop or a
                // wait that is over runs first.
                self.refresh_overlay();
                // Only when nothing has arrived: a stop already sent comes first.
                return self.run_queue().map(|_| None);
            }
            Some(Incoming::Binary(frame)) => {
                // The live model's voice (media kind 3): played only while
                // Live is on and spoken replies were asked for.
                if let Ok((MediaKind::VoiceOut, _, _, payload)) = media::decode(&frame)
                    && self.live
                    && self.cfg.voice
                    && !payload.is_empty()
                    && let Err(e) = self.b.audio_out.write(payload)
                {
                    self.log.push(format!("live voice: {e}"));
                }
                self.refresh_overlay();
                return Ok(None);
            }
            Some(Incoming::Closed) => return Err(closed(self.t.close_reason())),
            Some(Incoming::Text(t)) => t,
        };
        let event = BrainEvent::parse(&text)?;
        self.handle(&event)?;
        self.refresh_overlay();
        Ok(Some(event))
    }

    fn handle(&mut self, event: &BrainEvent) -> Result<(), String> {
        match event {
            BrainEvent::SessionCreated(c) => self.session = Some(c.session.clone()),
            BrainEvent::Label(l) => {
                if matches!(l.label.as_str(), "Paused" | "Listening") {
                    // The task ended. As on macOS, what is left never runs and
                    // nothing stays held; the brain forgets its holds here too.
                    self.queue.clear();
                    self.wake = None;
                    let _ = self.release_input();
                }
                self.labels.push(l.label.clone());
                let lower = l.label.to_lowercase();
                self.companion.state = if lower.contains("paused") {
                    CompanionState::Paused
                } else if lower.contains("listening") {
                    CompanionState::Listening
                } else if lower.contains("waiting") || lower.contains("confirm") {
                    CompanionState::Waiting
                } else {
                    CompanionState::Working
                };
                self.companion.label = l.label.clone();
            }
            BrainEvent::Say(s) => {
                self.said.push(s.text.clone());
                // Spoken replies are off by default: `say` is always written
                // in the tray, and only read out loud when the user turned
                // them on. A blank line speaks nothing.
                if self.cfg.voice && !s.text.trim().is_empty() {
                    self.b.speech.speak(&s.text);
                }
            }
            BrainEvent::Error(e) => {
                self.log.push(format!("brain error {}: {}", e.code, e.message));
                if e.code == "insert" || e.code == "bad_event" {
                    // That Insert will not come down.
                    self.insert_pending = false;
                    self.companion.state = CompanionState::Error;
                    self.companion.label = e.message.clone();
                }
                // A spoken request that could not be heard or transcribed
                // reads differently from every other brain error: silence,
                // a busy microphone, a running task, a missing key, too long
                // a recording, or a missing speech model.
                if let Some(problem) = voice::classify_brain_error(&e.code, &e.message) {
                    let line = voice::audio_line(problem, &e.message);
                    self.log.push(format!("voice: {line}"));
                    self.voice_note = Some(line.clone());
                    self.companion.state = CompanionState::Error;
                    self.companion.label = line;
                }
            }
            BrainEvent::Commands(c) => {
                self.queue.extend(c.cmds.iter().cloned());
                self.run_queue()?;
            }
            BrainEvent::ConfirmRequest(r) => {
                let approved = match self.cfg.confirm {
                    ConfirmPolicy::Approve if !self.stopped => Some(true),
                    ConfirmPolicy::Approve => Some(false),
                    ConfirmPolicy::Deny => Some(false),
                    ConfirmPolicy::Ask => None,
                };
                if let Some(approved) = approved {
                    self.log.push(format!("confirm {:?}: {}", approved, r.summary));
                    self.send(
                        ev::CONFIRM_REPLY,
                        &ConfirmReply {
                            confirm_id: r.confirm_id.clone(),
                            approved,
                            action_key: r.action_key.clone(),
                        },
                    )?;
                } else {
                    // Only one is shown: an earlier one still waiting is answered no
                    // (a confirmation is never dropped silently).
                    if self.pending.is_some() {
                        self.answer_confirm(false)?;
                    }
                    let countdown_s = safety::confirm_wait(r.countdown_s, self.cfg.confirm_countdown);
                    self.log
                        .push(format!("confirm waiting ({countdown_s} s): {}", r.summary));
                    self.pending = Some(PendingConfirm {
                        confirm_id: r.confirm_id.clone(),
                        summary: r.summary.clone(),
                        countdown_s,
                        at: self.now(),
                        action_key: r.action_key.clone(),
                        observation: r.observation.clone(),
                    });
                    self.companion.state = CompanionState::Confirm;
                    self.companion.label = r.summary.clone();
                }
            }
            BrainEvent::AxQuery(q) => {
                // Only the bound target's elements; without one, nothing (no
                // other app is read). A full-screen session with OCR on
                // answers with its newest OCR table (screen text only).
                let (elements, frame, windows) = match (self.binding(), self.frames.back().map(|(_, m)| *m)) {
                    (Some(target), Some(m)) => {
                        let tree = self.b.ax.tree(target, m.region, m.frame)?;
                        let mut windows: Vec<[i64; 4]> = tree
                            .iter()
                            .filter(|n| n.role == "window" && n.owner == Some(target))
                            .map(|n| n.rect)
                            .collect();
                        if windows.is_empty() && self.cfg.platform.as_deref() == Some("windows") {
                            // The UIA roots are the target's top-level windows,
                            // even when their control type is unknown.
                            windows = tree
                                .iter()
                                .filter(|n| n.owner == Some(target) && n.rect[2] > 0 && n.rect[3] > 0)
                                .map(|n| n.rect)
                                .collect();
                        }
                        (
                            privacy::element_table(&tree, target, m.frame).0,
                            Some(m.frame),
                            (!windows.is_empty()).then_some(windows),
                        )
                    }
                    (None, _) if self.cfg.ocr && self.b.ocr.available() => {
                        match self.tables.back().filter(|t| t.target.is_none()) {
                            Some(table) => {
                                let frame = self.frames.iter().find(|(s, _)| *s == table.seq).map(|(_, m)| m.frame);
                                (table.elements.clone(), frame, None)
                            }
                            None => (Vec::new(), None, None),
                        }
                    }
                    _ => (Vec::new(), None, None),
                };
                let app = match &self.cfg.scope {
                    CaptureScope::Private { name, .. } => Some(name.clone()),
                    CaptureScope::FullScreen { .. } => None,
                };
                self.send(
                    ev::AX_RESULT,
                    &AxResult {
                        query_id: q.query_id.clone(),
                        app,
                        elements,
                        windows,
                        frame,
                    },
                )?;
            }
            BrainEvent::TaskUpdated(t) => {
                // A task that ended will not wait for a confirmation any more.
                if matches!(t.state.as_str(), "done" | "stopped") {
                    self.pending = None;
                    self.insert_pending = false;
                    self.restore_clipboard();
                    self.companion.state = if t.state == "done" {
                        CompanionState::Done
                    } else {
                        CompanionState::Idle
                    };
                    self.companion.label = if t.state == "done" {
                        "Done".into()
                    } else {
                        "Stopped".into()
                    };
                } else if t.state == "active" {
                    // A resumed or new task invalidates an old approval.
                    if self.pending.is_some() {
                        self.answer_confirm(false)?;
                    }
                    self.companion.state = CompanionState::Working;
                    self.companion.label = if t.title.is_empty() {
                        "Working".into()
                    } else {
                        t.title.clone()
                    };
                }
            }
            BrainEvent::Other(_) => {}
            BrainEvent::ClockReport(_) => {}
            BrainEvent::LiveState(l) => {
                if l.on {
                    let provider = l.provider.clone().unwrap_or_else(|| self.live_provider.clone());
                    let fps = l.fps.unwrap_or(1.0).round() as i64;
                    self.live = true;
                    self.live_on = true;
                    self.live_detail = Some(format!(
                        "{} · {fps} fps",
                        provider.rsplit(':').next().unwrap_or(&provider)
                    ));
                    self.live_error = None;
                    self.live_frame_at = None;
                    // The microphone is opened only when this client asked
                    // for Live (`start_live`); a brain that starts a live
                    // session alone (a bench) gets screen frames but never
                    // opens the user's microphone.
                    self.companion.state = CompanionState::Listening;
                    self.companion.label = "Listening".into();
                } else {
                    self.close_live();
                    self.live = false;
                    self.live_on = false;
                    self.live_detail = None;
                    self.live_error = l.error.clone();
                }
                self.refresh_overlay();
            }
            BrainEvent::LiveTranscript(t) => {
                self.live_transcripts.push(t.clone());
                if self.live_transcripts.len() > KEEP_LIVE_LINES {
                    let drop = self.live_transcripts.len() - KEEP_LIVE_LINES;
                    self.live_transcripts.drain(..drop);
                }
            }
            BrainEvent::LiveActivity(a) => {
                if a.interrupted == Some(true) {
                    // Barge-in: drop the live model's queued voice at once.
                    self.b.audio_out.stop();
                }
                if a.who == "user" && a.active && self.live {
                    self.companion.state = CompanionState::Listening;
                    self.companion.label = "Listening".into();
                    self.refresh_overlay();
                }
            }
        }
        Ok(())
    }

    /// Run queued commands up to a `wait` that is not over, and send their
    /// results. It never sleeps: frames, queries and stop go on meanwhile.
    fn run_queue(&mut self) -> Result<(), String> {
        while let Some(c) = self.queue.front().cloned() {
            // The user moves first: a takeover or Esc twice since the last
            // command NACKs the rest, which then never run.
            if self.poll_user()? != Decision::Ignore {
                break;
            }
            if let Ok(Line::Wait { ms }) = lines::parse(&c.line)
                && !self.stopped
            {
                let now = Instant::now();
                if now < *self.wake.get_or_insert(now + Duration::from_millis(ms)) {
                    break;
                }
                self.wake = None;
            }
            let result = self.execute(&c);
            self.finished.push(result);
            self.queue.pop_front();
        }
        self.send_results()
    }

    fn send_results(&mut self) -> Result<(), String> {
        if self.finished.is_empty() {
            return Ok(());
        }
        let results = std::mem::take(&mut self.finished);
        self.results.extend(results.iter().cloned());
        self.send(ev::COMMAND_RESULTS, &CommandResults { results })
    }

    fn observation_stale(&self, obs: &Observation) -> Option<&'static str> {
        if let Some(seq) = obs.frame_seq
            && self.last_changed_seq > seq
            && self.accepted_obs_frame != Some(seq)
        {
            return Some("frame");
        }
        if let Some(table) = &obs.table {
            let current = self.tables.back().map(|t| t.name.as_str());
            if current != Some(table.as_str()) {
                return Some("table");
            }
        }
        None
    }

    fn save_clipboard(&mut self) {
        if self.clipboard_saved.is_none() {
            self.clipboard_saved = clipboard::save(self.b.clipboard.as_mut());
        }
    }

    fn restore_clipboard(&mut self) {
        let Some(saved) = self.clipboard_saved.take() else {
            return;
        };
        if let Err(e) = clipboard::restore(self.b.clipboard.as_mut(), saved) {
            self.log.push(format!("clipboard restore failed: {e}"));
        }
    }

    /// Commands executing now (diagnostics and reconciliation).
    pub fn inflight(&self) -> &[String] {
        &self.inflight
    }

    fn execute(&mut self, c: &WireCommand) -> CommandResult {
        self.inflight.push(c.cmd_id.clone());
        let outcome = self.run(c);
        self.inflight.retain(|id| id != &c.cmd_id);
        if outcome.is_ok()
            && let Some(seq) = c.observation.as_ref().and_then(|o| o.frame_seq)
        {
            self.accepted_obs_frame = Some(seq);
        }
        let at = self.now();
        match outcome {
            Ok(observed) => CommandResult {
                cmd_id: c.cmd_id.clone(),
                ok: true,
                at,
                error: None,
                observed: Some(observed),
            },
            Err(error) => CommandResult {
                cmd_id: c.cmd_id.clone(),
                ok: false,
                at,
                error: Some(error),
                observed: None,
            },
        }
    }

    fn run(&mut self, c: &WireCommand) -> Result<Value, String> {
        if self.stopped {
            return Err("bad_command: stopped by the user".into());
        }
        let line = lines::parse(&c.line).map_err(|e| format!("bad_command: {e}"))?;
        if let Some(obs) = &c.observation
            && let Some(why) = self.observation_stale(obs)
        {
            return Err(format!(
                "stale_observation: the {why} changed since this action was proposed"
            ));
        }
        // An Insert's `type` line, checked before any backend is picked.
        if self.insert_pending && matches!(line, Line::Type { .. }) {
            self.insert_pending = false;
            if let Some(refusal) = self.insert_refusal() {
                return Err(refusal);
            }
            self.save_clipboard();
        }
        // Drawings and Guide's pointer only land on the overlay: they never
        // post input, in every mode (Guide included).
        match &line {
            Line::Draw(spec) => return self.run_draw(c, spec),
            Line::ClearInk => {
                let n = self.board.clear();
                self.pointer = None;
                self.refresh_overlay();
                return Ok(json!({ "via": "overlay", "cleared": n }));
            }
            Line::Point { x, y, label } => return self.point(c, *x, *y, label.clone(), None),
            Line::PointElement { n, label } => return self.point_element(c, *n, label.clone()),
            _ => {}
        }
        if !line.posts_input() {
            return Ok(json!({ "via": "noop" }));
        }
        // Open and copy act without a frame point or a bound target, and check
        // the mode themselves.
        if let Line::Open { target } = &line {
            return self.open(c, target);
        }
        if let Line::Copy { .. } = &line {
            return self.copy(c);
        }
        let target = self.binding();
        safety::check_mode(self.cfg.mode, c.mode, self.cfg.drive_consent, target.is_some())?;
        // A verified select-all lasts only for the next line of the batch.
        let selected_all = self.selected_all.take();
        if selected_all.is_some()
            && self.cfg.mode == Mode::Background
            && selected_all == target
            && let Line::Type { text } = &line
        {
            // The whole field was selected: replace it through accessibility
            // and verify the result (an ambiguous write is never an append).
            self.b.ax.replace_selection(target.unwrap(), text)?;
            return Ok(json!({ "via": "ax-value" }));
        }
        if matches!(&line, Line::Press { keys } if select_all(keys))
            && self.cfg.mode == Mode::Background
            && self.b.input.held().is_empty()
        {
            // Background cannot hold a modifier: `press control+a` is an
            // accessibility select-all, verified before it is acknowledged.
            let target = target.ok_or("no_target_app")?;
            if let Some(detail) = self.b.ax.select_all(target)? {
                self.log.push(format!("selected all: {detail}"));
                self.selected_all = Some(target);
                return Ok(json!({ "via": "ax-select-all" }));
            }
        }
        if line.is_element() {
            return self.run_element(c, &line);
        }
        if matches!(&line, Line::Release { key } if key == "all") {
            if self.cfg.mode == Mode::DryRun {
                return Ok(json!({ "via": "dry-run", "planned": ["release all"] }));
            }
            // The brain's own `release all` ends a drag where the pointer is.
            let released = self.release(false);
            return Ok(json!({ "via": "hid-events", "released": released }));
        }
        let seq = c.frame_seq.or(c.seq).ok_or("no_frame_mapping")?;
        let mapping = self
            .frames
            .iter()
            .find(|(s, _)| *s == seq)
            .map(|(_, m)| *m)
            .ok_or("no_frame_mapping")?;
        let events = plan::plan(&line, &mapping)?;
        if self.cfg.mode == Mode::DryRun {
            let planned: Vec<String> = events.iter().map(ToString::to_string).collect();
            return Ok(json!({ "via": "dry-run", "planned": planned }));
        }
        match self.b.input.post(&events, self.cfg.mode, target) {
            Ok(via) => Ok(json!({ "via": via })),
            Err(e) => {
                // Part of the events may have gone out: let go of anything
                // the agent still holds before reporting the failure.
                let released = self.release_input();
                if !released.is_empty() {
                    self.log.push(format!("released after a failed post: {released:?}"));
                }
                if self.cfg.platform.as_deref() == Some("windows")
                    && self.cfg.mode == Mode::Background
                    && e == "off_target_window"
                    && let Some(hint) = refusal_hint(&events)
                {
                    self.refusals.push(InputRefusal {
                        cmd_id: c.cmd_id.clone(),
                        hint,
                    });
                }
                Err(e)
            }
        }
    }

    /// Let go of every key and button the agent holds (drive mode), as a stop
    /// does: a held mouse button goes back to where it went down first.
    /// Also restores the user's clipboard if a copy or Insert replaced it.
    /// Returns the names released; a failure is logged, never fatal.
    pub fn release_input(&mut self) -> Vec<String> {
        let released = self.release(true);
        self.restore_clipboard();
        released
    }

    fn release(&mut self, back: bool) -> Vec<String> {
        if self.cfg.mode.posts_nothing() {
            return Vec::new();
        }
        let res = if back {
            self.b.input.let_go()
        } else {
            self.b.input.release_all()
        };
        match res {
            Ok(names) => names,
            Err(e) => {
                self.log.push(format!("release failed: {e}"));
                Vec::new()
            }
        }
    }

    /// The OS user-input monitor, polled between brain messages and before
    /// every command.
    pub fn set_user_monitor(&mut self, monitor: UserMonitor) {
        self.monitor = Some(monitor);
    }

    /// Feed everything the user did since the last poll to the session.
    /// Returns the strongest decision (KillAll over Interrupt over Ignore).
    pub fn poll_user(&mut self) -> Result<Decision, String> {
        let events = match self.monitor.as_mut() {
            Some(m) => m(),
            None => return Ok(Decision::Ignore),
        };
        let mut strongest = Decision::Ignore;
        for e in events {
            match self.on_user_event(e)? {
                Decision::KillAll => strongest = Decision::KillAll,
                Decision::Interrupt if strongest == Decision::Ignore => strongest = Decision::Interrupt,
                _ => {}
            }
        }
        Ok(strongest)
    }

    /// `open "name"`: no input events. A session with a target app opens only
    /// that app (`Notepad` is `notepad.exe`). Dry-run resolves and reports
    /// only. Background opens without bringing anything forward; Drive brings
    /// it forward; Guide never acts.
    fn open(&mut self, c: &WireCommand, name: &str) -> Result<Value, String> {
        // No bound target is needed to open something.
        safety::check_mode(self.cfg.mode, c.mode, self.cfg.drive_consent, true)?;
        let app = |s: &str| s.trim().to_lowercase().trim_end_matches(".exe").to_string();
        if let CaptureScope::Private { name: target, .. } = &self.cfg.scope
            && app(name) != app(target)
        {
            return Err("off_target_app".into());
        }
        let kind = self.b.desktop.resolve_open(name).ok_or("open_not_found")?;
        if self.cfg.mode == Mode::DryRun {
            return Ok(json!({ "via": "dry-run", "planned": ["open"], "open": kind.as_str() }));
        }
        let activate = self.cfg.mode == Mode::Drive;
        if let Err(e) = self.b.desktop.open(name, activate) {
            self.log.push(format!("open failed: {e}"));
            return Err("open_failed".into());
        }
        Ok(json!({ "via": "workspace", "open": kind.as_str() }))
    }

    /// `copy X Y W H`: the picture the brain cut from the frame goes on the
    /// clipboard. No input events. Dry-run reports only; Guide never acts.
    fn copy(&mut self, c: &WireCommand) -> Result<Value, String> {
        safety::check_mode(self.cfg.mode, c.mode, self.cfg.drive_consent, true)?;
        let png = clipboard::clipboard_png(c.image.as_ref()).map_err(|e| format!("bad_command: {e}"))?;
        if self.cfg.mode == Mode::DryRun {
            return Ok(json!({ "via": "dry-run", "copied": "picture" }));
        }
        self.save_clipboard();
        if let Err(e) = self.b.clipboard.write_png(&png) {
            self.log.push(format!("copy failed: {e}"));
            return Err("copy_failed".into());
        }
        Ok(json!({ "via": "clipboard", "copied": "picture" }))
    }

    /// Ask the brain to type `text` into the focused field (`answer.insert`).
    /// The brain runs it as a `type` command through the safety gate in the
    /// session's mode. Returns whether anything was sent.
    pub fn insert_answer(&mut self, text: &str) -> Result<bool, String> {
        let Some(t) = draw::for_insert(text) else {
            return Ok(false);
        };
        self.insert_pending = true;
        self.send(ev::ANSWER_INSERT, &AnswerInsert { text: t })?;
        Ok(true)
    }

    /// True while an Insert waits for its `type` line (or for the brain's
    /// error that it will not come down).
    pub fn insert_pending(&self) -> bool {
        self.insert_pending
    }

    /// Private mode in Drive: Insert types only into the shared app, so that
    /// app must be frontmost. Background types into that app's own windows;
    /// Dry run and Guide never act.
    fn insert_refusal(&self) -> Option<String> {
        if self.cfg.mode != Mode::Drive {
            return None;
        }
        let CaptureScope::Private { name, .. } = &self.cfg.scope else {
            return None;
        };
        let front = self.binding().is_some_and(|b| self.b.desktop.frontmost() == Some(b));
        if front {
            None
        } else {
            Some(format!(
                "off_target_app: Private mode inserts only into {name}; switch to it and try again"
            ))
        }
    }

    /// Put plain text (the answer card's Copy) on the clipboard. Returns an
    /// error when nothing was on the clipboard; never sent to the brain.
    pub fn copy_text(&mut self, text: &str) -> Result<(), String> {
        let plain = draw::plain_answer(text);
        if plain.is_empty() {
            return Err("copy_failed".into());
        }
        match self.b.clipboard.write_text(&plain) {
            Ok(()) => Ok(()),
            Err(e) => {
                self.log.push(format!("copy failed: {e}"));
                Err(e)
            }
        }
    }

    fn send_draw_event(&mut self, kind: &str, ids: Option<Vec<String>>, by: &str) -> Result<(), String> {
        self.send(
            ev::DRAW_EVENT,
            &DrawEvent {
                kind: kind.into(),
                ids,
                by: Some(by.into()),
            },
        )
    }

    /// One Esc or the menu: clear every drawing and tell the brain
    /// (`draw.event cleared`, by `by`). Returns how many were cleared.
    pub fn clear_drawings(&mut self, by: &str) -> Result<usize, String> {
        let ids = self.board.names();
        let n = self.board.clear();
        self.pointer = None;
        if n > 0 {
            self.send_draw_event("cleared", (!ids.is_empty()).then_some(ids), by)?;
            self.refresh_overlay();
        }
        Ok(n)
    }

    fn expire_overlay(&mut self) {
        let now = self.now();
        self.board.expire(now);
        if self.pointer.as_ref().is_some_and(|p| p.until <= now) {
            self.pointer = None;
        }
    }

    /// Show the overlay's next frame: the drawings on screen, the companion
    /// and Guide's pointer, and whether the drawing layer reaches the model's
    /// frames. Errors are logged once, never fatal.
    pub fn refresh_overlay(&mut self) {
        let now = self.now();
        let mut companion = self.companion.clone();
        if let Some(p) = &self.pending {
            companion.state = CompanionState::Confirm;
            companion.confirm = Some(p.summary.clone());
            companion.remaining_s = p.remaining(now);
            companion.label = p.summary.clone();
        } else {
            companion.confirm = None;
            companion.remaining_s = 0.0;
        }
        let view = OverlayView {
            items: self.board.items.clone(),
            companion,
            pointer: self.pointer.clone().filter(|p| p.until > now),
            now,
            visible_to_model: self.cfg.drawings_visible && matches!(self.cfg.scope, CaptureScope::FullScreen { .. }),
            drawings: self.cfg.drawings,
        };
        match self.b.overlay.show(&view) {
            Ok(()) => self.overlay_error = None,
            Err(e) => {
                if self.overlay_error.as_deref() != Some(e.as_str()) {
                    self.log.push(format!("overlay: {e}"));
                    self.overlay_error = Some(e);
                }
            }
        }
    }

    /// Clicks on the overlay since the last call: Copy puts the answer on
    /// the clipboard, Insert sends `answer.insert`, Close dismisses the
    /// drawing and tells the brain (`draw.event dismissed`). Returns how
    /// many were handled.
    pub fn poll_overlay(&mut self) -> Result<usize, String> {
        let events = self.b.overlay.poll();
        let mut n = 0;
        for ev in events {
            match ev {
                OverlayEvent::Copy(id) => {
                    let Some(item) = self.board.items.iter().find(|i| i.id == id) else {
                        continue;
                    };
                    let text = item.spec.text.clone().unwrap_or_default();
                    if !text.is_empty() && self.copy_text(&text).is_ok() {
                        n += 1;
                    }
                }
                OverlayEvent::Insert(id) => {
                    let Some(item) = self.board.items.iter().find(|i| i.id == id) else {
                        continue;
                    };
                    let text = item.spec.text.clone().unwrap_or_default();
                    if self.insert_answer(&text)? {
                        n += 1;
                    }
                }
                OverlayEvent::Close(id) => {
                    let Some(item) = self.board.dismiss(&id) else {
                        continue;
                    };
                    let ids = item.name().map(|s| vec![s.to_string()]);
                    self.send_draw_event("dismissed", ids, "user")?;
                    n += 1;
                }
            }
        }
        if n > 0 {
            self.refresh_overlay();
        }
        Ok(n)
    }

    /// The drawings on screen (for tests and the tray).
    pub fn board(&self) -> &DrawBoard {
        &self.board
    }

    /// An element of a table the brain named: its frame in global points
    /// (mapped from the pixels of the frame that produced the table) and the
    /// bound target it belongs to. OCR rows on the whole screen have no
    /// bound target.
    fn table_element(&self, c: &WireCommand, n: u32) -> Result<(Rect, Option<TargetBinding>), String> {
        let r = c.element.as_ref().ok_or("bad_command: element line without a table")?;
        if r.n != n {
            return Err("bad_command: element id differs from the table reference".into());
        }
        let table = self
            .tables
            .iter()
            .rev()
            .find(|t| t.name == r.table)
            .ok_or("stale_target")?;
        let el = table.elements.iter().find(|e| e.n == Some(n)).ok_or("stale_target")?;
        if table.frame[0] == 0 || table.frame[1] == 0 {
            return Err("no_frame_mapping".into());
        }
        let m = self
            .frames
            .iter()
            .find(|(s, _)| *s == table.seq)
            .map(|(_, m)| *m)
            .ok_or("no_frame_mapping")?;
        let sx = m.region[2] / table.frame[0] as f64;
        let sy = m.region[3] / table.frame[1] as f64;
        let rect = Rect::new(
            m.region[0] + el.x as f64 * sx,
            m.region[1] + el.y as f64 * sy,
            el.w as f64 * sx,
            el.h as f64 * sy,
        );
        Ok((rect, table.target))
    }

    /// `point X Y ["label"]` (or `point #N` at an element's centre): show
    /// Guide's ring and label on the overlay (never input), then ack it.
    fn point(
        &mut self,
        c: &WireCommand,
        x: i64,
        y: i64,
        label: Option<String>,
        at: Option<[f64; 2]>,
    ) -> Result<Value, String> {
        let g = match at {
            Some(p) => p,
            None => {
                let seq = c.frame_seq.or(c.seq).ok_or("no_frame_mapping")?;
                let m = self
                    .frames
                    .iter()
                    .find(|(s, _)| *s == seq)
                    .map(|(_, m)| *m)
                    .ok_or("no_frame_mapping")?;
                let (gx, gy) = m.to_global(x, y)?;
                [gx, gy]
            }
        };
        self.pointer = Some(GuidePointer {
            x: g[0],
            y: g[1],
            label,
            until: self.now() + draw::GUIDE_LIFE,
        });
        self.refresh_overlay();
        Ok(json!({ "via": "overlay" }))
    }

    fn point_element(&mut self, c: &WireCommand, n: u32, label: Option<String>) -> Result<Value, String> {
        let (rect, target) = self.table_element(c, n)?;
        self.point(c, 0, 0, label, Some(rect.mid()))?;
        let _ = target;
        Ok(json!({ "via": "overlay" }))
    }

    /// A draw line: place it, check it (drawing paused, password fields,
    /// limits), show it on the overlay, then acknowledge with `observed.via`
    /// overlay. A refusal is an ordinary error (`draw_secure_field`,
    /// `draw_limit`, `draw_paused`); the brain tells the model and the run
    /// goes on. A draw line never posts input.
    fn run_draw(&mut self, c: &WireCommand, spec: &DrawSpec) -> Result<Value, String> {
        let seq = c.frame_seq.or(c.seq);
        let mapping = match seq {
            Some(s) => self.frames.iter().find(|(q, _)| *q == s).map(|(_, m)| *m),
            None => self.frames.back().map(|(_, m)| *m),
        };
        let mut element_rect: Option<Rect> = None;
        let mut element_target: Option<TargetBinding> = None;
        if let Some(n) = spec.element {
            let (rect, target) = self.table_element(c, n)?;
            element_rect = Some(rect);
            element_target = target;
        }
        if spec.shape == DrawShape::Erase {
            if let Some(name) = &spec.id {
                self.board.erase_name(name);
            } else if let Some(m) = mapping
                && let Some(place) = draw::place(spec, Some(&m), None, None)
            {
                self.board.erase_touching(&place.rect);
            }
            self.refresh_overlay();
            return Ok(json!({ "via": "overlay" }));
        }
        if !self.cfg.drawings {
            return Err("draw_paused: the user turned drawing off".into());
        }
        if element_rect.is_none()
            && let Some(m) = mapping
        {
            draw::check_bounds(spec, m.frame[0] as i64, m.frame[1] as i64).map_err(|e| format!("bad_command: {e}"))?;
        }
        let pointer = self.b.desktop.pointer().unwrap_or([0.0, 0.0]);
        let displays = self.b.capture.displays();
        let mut guess = pointer;
        if let Some(r) = &element_rect {
            guess = r.mid();
        } else if let Some(m) = mapping
            && spec.nums.len() >= 2
        {
            let sx = m.region[2] / m.frame[0] as f64;
            let sy = m.region[3] / m.frame[1] as f64;
            guess = [
                m.region[0] + (spec.nums[0] as f64 + 0.5) * sx,
                m.region[1] + (spec.nums[1] as f64 + 0.5) * sy,
            ];
        }
        let bounds = draw::display_for(guess, &displays).map(draw::display_bounds);
        let free = spec.shape == DrawShape::Answer && spec.nums.is_empty() && spec.element.is_none();
        let placed = match draw::place(spec, mapping.as_ref(), element_rect, bounds) {
            Some(p) => p,
            None if spec.shape == DrawShape::Answer => {
                DrawPlacement::new(Rect::new(pointer[0], pointer[1], 0.0, 0.0), Vec::new(), Some(pointer))
            }
            None => return Err("no_frame_mapping".into()),
        };
        // The password fields of the app the drawing sits on: frames only,
        // never values, and nothing is drawn over one.
        let target = self.binding().or(element_target).or_else(|| {
            if free {
                None
            } else {
                self.b.desktop.target_at(placed.rect.mid())
            }
        });
        let fields = if free {
            Vec::new()
        } else {
            match target {
                Some(t) => self.b.ax.secure_fields(t).unwrap_or_default(),
                None => Vec::new(),
            }
        };
        if draw::secure_covers(&placed, spec.shape, &fields) {
            return Err("draw_secure_field: never drawn over a password field".into());
        }
        let mut draw_time = 0.45;
        if spec.shape.is_ink() || spec.shape == DrawShape::Stroke {
            let speed = spec.speed.unwrap_or(match spec.shape {
                DrawShape::Marker => 900,
                DrawShape::Stroke => 1400,
                _ => 700,
            }) as f64;
            draw_time = draw::polyline_duration(&placed.points, speed);
        }
        let mut item = DrawItem::new("", spec.clone(), placed, self.now(), draw_time);
        item.on_element = spec.element.is_some();
        self.board.add(item)?;
        self.refresh_overlay();
        Ok(json!({ "via": "overlay" }))
    }

    fn run_element(&mut self, c: &WireCommand, line: &Line) -> Result<Value, String> {
        let r = c.element.as_ref().ok_or("bad_command: element line without a table")?;
        let n = match line {
            Line::PressElement { n } | Line::TypeElement { n, .. } | Line::FocusElement { n } => *n,
            _ => unreachable!(),
        };
        if n != r.n {
            return Err("bad_command: element id differs from the table reference".into());
        }
        let (table, table_target) = self
            .tables
            .iter()
            .rev()
            .find(|t| t.name == r.table)
            .map(|t| (t.elements.clone(), t.target))
            .ok_or_else(|| {
                // No table at all: a full-screen session without OCR has no
                // target app to act on (as before element tables).
                if self.binding().is_none() && !(self.cfg.ocr && self.b.ocr.available()) {
                    "no_target_app".to_string()
                } else {
                    "stale_target".to_string()
                }
            })?;
        let el = table.iter().find(|e| e.n == Some(n)).cloned().ok_or("stale_target")?;
        if el.source.as_deref() == Some("ocr") {
            return self.run_ocr_element(c, line, &el, table_target);
        }
        let target = self.binding().ok_or("no_target_app")?;
        // Re-read: the element must still be there with the same role, name and frame.
        let m = self.frames.back().map(|(_, m)| *m).ok_or("no_frame_mapping")?;
        let tree = self.b.ax.tree(target, m.region, m.frame)?;
        let (now, _) = privacy::element_table(&tree, target, m.frame);
        let same = |e: &AxElement| {
            e.role == el.role
                && (
                    e.title.as_ref(),
                    e.label.as_ref(),
                    e.placeholder.as_ref(),
                    e.id.as_ref(),
                ) == (
                    el.title.as_ref(),
                    el.label.as_ref(),
                    el.placeholder.as_ref(),
                    el.id.as_ref(),
                )
                && (e.x - el.x).abs() <= 1
                && (e.y - el.y).abs() <= 1
                && (e.w - el.w).abs() <= 1
                && (e.h - el.h).abs() <= 1
        };
        let current = now.into_iter().find(same).ok_or("stale_target")?;
        let action = match line {
            Line::PressElement { .. } => AxAction::Press,
            Line::FocusElement { .. } => AxAction::Focus,
            Line::TypeElement { text, .. } => AxAction::Insert(text.clone()),
            _ => unreachable!(),
        };
        if current.enabled == Some(false) && action != AxAction::Focus {
            return Err("element_disabled".into());
        }
        // Background mode must not steal foreground focus (#747): a Focus
        // action (or Press on a text field, which focuses) is refused
        // recoverably so the planner can use coordinates or ask for Drive.
        // Dry-run above already planned it without posting anything.
        if self.cfg.mode == Mode::Background
            && (matches!(action, AxAction::Focus)
                || (matches!(action, AxAction::Press)
                    && matches!(current.role.as_str(), "field" | "combobox" | "document")))
        {
            return Err(
                "background_focus: focusing would steal the foreground in Background mode; use coordinates or Drive mode"
                    .into(),
            );
        }
        let read_back = json!({ "role": current.role, "title": current.title, "label": current.label });
        if self.cfg.mode == Mode::DryRun {
            let verb = match action {
                AxAction::Press => "press",
                AxAction::Focus => "focus",
                AxAction::Insert(_) => "insert",
            };
            return Ok(json!({ "via": "dry-run", "planned": [format!("ax {verb} #{n}")], "element": read_back }));
        }
        let via = self.b.ax.act(target, &current, &action)?;
        Ok(json!({ "via": via, "element": read_back }))
    }

    /// `press #N` on an OCR row: screen text, not an app control, so the
    /// client clicks the centre of the OCR box (a left click at its global
    /// point, mapped from the frame the table was read for). The mode gate
    /// still applies (Guide never acts; Background needs a bound target);
    /// Dry-run plans the click and posts nothing. `focus #N` and `type #N`
    /// are refused: OCR text has no field to focus or type into.
    fn run_ocr_element(
        &mut self,
        c: &WireCommand,
        line: &Line,
        el: &AxElement,
        table_target: Option<TargetBinding>,
    ) -> Result<Value, String> {
        let read_back = json!({ "role": el.role, "title": el.title, "source": "ocr" });
        if !matches!(line, Line::PressElement { .. }) {
            return Err("bad_command: OCR text is not a field; use press #N to click its box".into());
        }
        let table_seq = self
            .tables
            .iter()
            .rev()
            .find(|t| t.name == c.element.as_ref().map(|r| r.table.as_str()).unwrap_or_default())
            .map(|t| t.seq)
            .ok_or("stale_target")?;
        let mapping = self
            .frames
            .iter()
            .find(|(s, _)| *s == table_seq)
            .map(|(_, m)| *m)
            .ok_or("no_frame_mapping")?;
        if mapping.frame[0] == 0 || mapping.frame[1] == 0 {
            return Err("no_frame_mapping".into());
        }
        // The box's centre in global points (frame pixels through the mapping
        // of the frame that produced the table), clamped inside the frame.
        let cx = (el.x + el.w / 2).clamp(0, mapping.frame[0] as i64 - 1);
        let cy = (el.y + el.h / 2).clamp(0, mapping.frame[1] as i64 - 1);
        let (gx, gy) = mapping.to_global(cx, cy)?;
        let mode = self.cfg.mode;
        let target = self.binding().or(table_target);
        safety::check_mode(mode, c.mode, self.cfg.drive_consent, target.is_some())?;
        let events = [
            plan::PlannedEvent::MouseMove { x: gx, y: gy },
            plan::PlannedEvent::MouseDown {
                button: lines::Button::Left,
            },
            plan::PlannedEvent::MouseUp {
                button: lines::Button::Left,
            },
        ];
        if mode == Mode::DryRun {
            let planned: Vec<String> = events.iter().map(ToString::to_string).collect();
            return Ok(json!({ "via": "dry-run", "planned": planned, "element": read_back }));
        }
        match self.b.input.post(&events, mode, target) {
            Ok(via) => Ok(json!({ "via": via, "element": read_back })),
            Err(e) => {
                let released = self.release_input();
                if !released.is_empty() {
                    self.log.push(format!("released after a failed post: {released:?}"));
                }
                Err(e)
            }
        }
    }

    /// Feed one user input event from the OS monitor. Esc twice stops the
    /// session for good; other user input NACKs what is in flight.
    ///
    /// Takeover follows the macOS client: it applies while commands are in
    /// flight or the agent holds a key or button, and not in background or
    /// guide mode (the user keeps working elsewhere there). Esc twice applies
    /// in every mode. Both let go of whatever the agent holds.
    pub fn on_user_event(&mut self, e: UserEvent) -> Result<Decision, String> {
        let interrupts = !matches!(self.cfg.mode, Mode::Background | Mode::Guide);
        let busy = interrupts && (!self.queue.is_empty() || !self.b.input.held().is_empty());
        let d = self.arbiter.observe(e, busy);
        // One Esc silences any spoken reply and clears every drawing (the
        // brain hears `draw.event cleared`); Esc twice still stops
        // everything.
        if e.tag != safety::EVENT_TAG && matches!(e.kind, UserEventKind::KeyDown { escape: true }) {
            self.b.speech.stop();
            self.clear_drawings("user")?;
        }
        let scope = match d {
            Decision::Ignore => return Ok(d),
            Decision::Interrupt => NackScope::UserInput,
            Decision::KillAll => {
                self.stopped = true;
                self.b.speech.stop();
                self.stop_talk();
                // Esc twice ends Live too: the microphone closes and queued
                // live voice is dropped.
                self.stop_live(false);
                // A confirmation still waiting is denied: never left unanswered.
                if self.pending.is_some() {
                    self.answer_confirm(false)?;
                }
                NackScope::Escape
            }
        };
        self.selected_all = None;
        self.insert_pending = false;
        let released = self.release_input();
        self.wake = None;
        let cmd_ids: Vec<String> = self.queue.drain(..).map(|c| c.cmd_id).collect();
        let at = self.now();
        self.finished.extend(cmd_ids.iter().map(|id| CommandResult {
            cmd_id: id.clone(),
            ok: false,
            at,
            error: Some("bad_command: interrupted by the user".into()),
            observed: None,
        }));
        let nack = InputNack {
            scope,
            cmd_ids,
            released,
        };
        self.send(ev::INPUT_NACK, &nack)?;
        self.send_results()?;
        Ok(d)
    }

    /// `client.state` with the pointer and held keys. `frontmost` is the
    /// frontmost app instance; only the target's name is ever sent.
    pub fn send_state(
        &mut self,
        held: Vec<String>,
        pointer: Point,
        frontmost: Option<TargetBinding>,
    ) -> Result<(), String> {
        let front = privacy::frontmost_for_wire(frontmost, &self.cfg.scope, &|b| self.b.desktop.app_name(b));
        let url = self
            .cfg
            .scope
            .binding()
            .or(frontmost)
            .and_then(|b| self.b.ax.page_url(b));
        let state = ClientState {
            held,
            frontmost_app: front,
            pointer,
            drive_consent: (self.cfg.mode == Mode::Drive).then_some(self.cfg.drive_consent),
            url,
        };
        self.send(ev::CLIENT_STATE, &state)
    }

    /// The confirmation the page should show, if one is waiting for Now or
    /// Cancel.
    pub fn pending_confirm(&self) -> Option<&PendingConfirm> {
        self.pending.as_ref()
    }

    /// Seconds left before the pending confirmation is denied.
    pub fn confirm_remaining(&self) -> Option<f64> {
        self.pending.as_ref().map(|p| p.remaining(self.now()))
    }

    /// Answer the pending confirmation: `Now` approves it, `Cancel` denies it.
    /// The approval is bound to the exact action and observed state: when a
    /// newer changed frame or table no longer matches, it is invalidated
    /// (answered no) and the echoed action key is returned. Returns whether
    /// one was waiting; the reply goes to the brain either way.
    pub fn answer_confirm(&mut self, approved: bool) -> Result<bool, String> {
        let Some(p) = self.pending.take() else {
            return Ok(false);
        };
        let mut approved = approved;
        if approved
            && let Some(obs) = &p.observation
            && let Some(why) = self.observation_stale(obs)
        {
            approved = false;
            self.log.push(format!(
                "confirm invalidated: the {why} changed since the action was proposed"
            ));
        }
        self.log.push(format!("confirm {:?}: {}", approved, p.summary));
        self.send(
            ev::CONFIRM_REPLY,
            &ConfirmReply {
                confirm_id: p.confirm_id,
                approved,
                action_key: p.action_key,
            },
        )?;
        Ok(true)
    }

    /// Deny the pending confirmation when its countdown ran out. Returns
    /// whether one expired and was denied.
    pub fn expire_confirm(&mut self) -> Result<bool, String> {
        match &self.pending {
            Some(p) if p.remaining(self.now()) > 0.0 => Ok(false),
            Some(_) => {
                self.log.push("confirmation timed out: denied".into());
                self.answer_confirm(false)
            }
            None => Ok(false),
        }
    }

    /// Send `client.state` when it changed: held keys, the frontmost target,
    /// consent, or the pointer by at least 50 global points. Only the target's
    /// name is ever sent (Private mode never names another app). Returns
    /// whether a state was sent; a client whose pointer cannot be read sends
    /// none.
    pub fn publish_state(&mut self) -> Result<bool, String> {
        let Some(pointer) = self.b.desktop.pointer() else {
            return Ok(false);
        };
        let held = self.b.input.held();
        let front = privacy::frontmost_for_wire(self.b.desktop.frontmost(), &self.cfg.scope, &|b| {
            self.b.desktop.app_name(b)
        });
        let consent = (self.cfg.mode == Mode::Drive).then_some(self.cfg.drive_consent);
        let url = self
            .cfg
            .scope
            .binding()
            .or_else(|| self.b.desktop.frontmost())
            .and_then(|b| self.b.ax.page_url(b));
        let key: StateKey = (
            held.clone(),
            front.clone(),
            (pointer[0] / 50.0).round() as i64,
            (pointer[1] / 50.0).round() as i64,
            consent,
            url.clone(),
        );
        if self.last_state.as_ref() == Some(&key) {
            return Ok(false);
        }
        self.last_state = Some(key);
        let state = ClientState {
            held,
            frontmost_app: front,
            pointer: Point {
                x: pointer[0].round(),
                y: pointer[1].round(),
            },
            drive_consent: consent,
            url,
        };
        self.send(ev::CLIENT_STATE, &state)?;
        Ok(true)
    }

    /// The CLI prints these once at exit, after releasing input.
    pub fn refusal_hints(&self) -> impl Iterator<Item = String> + '_ {
        self.refusals.iter().map(|r| format!("{}: {}", r.cmd_id, r.hint))
    }
}

/// `press control+a` (Windows ctrl): selecting all the text in the focused
/// field. Exactly two keys, one of them `a`.
pub fn select_all(keys: &[String]) -> bool {
    keys.len() == 2
        && keys.iter().any(|k| k.eq_ignore_ascii_case("a"))
        && keys
            .iter()
            .any(|k| matches!(k.to_ascii_lowercase().as_str(), "control" | "ctrl" | "rightcontrol"))
}

/// Exit, an error or a panic: silence Freefall, close the microphone and
/// never leave a key or button down.
impl<T: Transport> Drop for Client<T> {
    fn drop(&mut self) {
        self.b.speech.stop();
        if self.talking {
            self.talking = false;
            let _ = self.b.audio.stop();
        }
        if self.b.audio.running() {
            let _ = self.b.audio.stop();
        }
        self.b.audio_out.stop();
        let _ = self.release_input();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_refusal_hint_needs_one_unambiguous_input_family() {
        use crate::lines::parse;
        use crate::plan::plan;
        let m = Mapping {
            region: [0.0, 0.0, 10.0, 10.0],
            frame: [10, 10],
        };
        let planned = |l: &str| plan(&parse(l).unwrap(), &m).unwrap();
        assert_eq!(refusal_hint(&planned("click 1 1")), Some(POINTER_REFUSAL_HINT));
        assert_eq!(refusal_hint(&planned(r#"type "x""#)), Some(KEYBOARD_REFUSAL_HINT));
        assert_eq!(refusal_hint(&planned("press a")), Some(KEYBOARD_REFUSAL_HINT));
        assert_eq!(refusal_hint(&planned("wait 10")), None, "sleeps only");
        assert_eq!(refusal_hint(&[]), None, "nothing to post");
        let mixed = [planned("click 1 1"), planned("press a")].concat();
        assert_eq!(refusal_hint(&mixed), None, "both families: no guess");
    }
}
