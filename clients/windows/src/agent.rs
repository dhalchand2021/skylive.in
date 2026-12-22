//! The long-lived session behind the Windows tray app.
//!
//! One worker thread starts the brain only when it needs one, owns the client
//! session and its real or fake backends, and stops either the task (Stop) or
//! the brain it started (Quit). The tray UI only sends commands and draws the
//! latest [`Status`], so its message loop never blocks on capture or a model.

use std::collections::{HashMap, HashSet};
use std::path::PathBuf;
use std::process::{Child, ChildStdin};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, Receiver, Sender};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

use freefall_client_core::backend::Backends;
use freefall_client_core::privacy::{CaptureScope, TargetBinding};
use freefall_client_core::protocol::{BrainEvent, Mode};
use freefall_client_core::safety::UserEvent;
use freefall_client_core::transport::WsTransport;
use freefall_client_core::voice;
use freefall_client_core::{Client, ClientConfig};

use crate::CLIENT_NAME;
use crate::history::{self, MemoryStore, Step, TaskBook, TaskRecord};
use crate::sharing;
use crate::tray::{self, BRAIN_PORT, BrainCommand, Settings, Shortcut};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Phase {
    Onboarding,
    Starting,
    Ready,
    Running,
    Stopped,
    Error,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum BrainState {
    #[default]
    NotStarted,
    Starting,
    Owned,
    External,
    Stopped,
}

impl BrainState {
    pub fn label(self) -> &'static str {
        match self {
            BrainState::NotStarted => "not started",
            BrainState::Starting => "starting",
            BrainState::Owned => "started by Freefall",
            BrainState::External => "already running (not managed by Freefall)",
            BrainState::Stopped => "stopped",
        }
    }
}

/// A confirmation the page is showing: Now approves, Cancel or its countdown
/// denies it.
#[derive(Debug, Clone, PartialEq)]
pub struct ConfirmPrompt {
    pub summary: String,
    /// Whole seconds left before it is denied.
    pub remaining_s: u32,
}

/// Everything the tray menu, Ask window and status window show.
#[derive(Debug, Clone, PartialEq)]
pub struct Status {
    pub phase: Phase,
    pub demo: bool,
    pub brain: BrainState,
    /// The input mode of the current session (the demo is always a dry run).
    pub mode: Mode,
    /// The confirmation waiting for Now or Cancel, if any.
    pub confirm: Option<ConfirmPrompt>,
    /// One line for the tray tip and the menu (`Ready`, `Thinking`, ...).
    pub line: String,
    /// The current or latest task title.
    pub task: String,
    /// The latest `say` lines from the brain.
    pub answer: String,
    pub error: Option<String>,
    pub last_request: Option<String>,
    /// Plain words about the brain in use: an external brain never gets the
    /// keys saved in the app (it keeps its own environment).
    pub brain_note: Option<String>,
    /// The active scope and recipient: "Screen → OpenAI", "Private: Safari →
    /// OpenAI", or while idle "Shared with OpenAI when you ask".
    pub sharing: String,
    /// True while the talk keys are held and the microphone is listening.
    pub listening: bool,
    /// Live is on (or starting): the microphone streams continuously to the
    /// live model and screen frames go to it.
    pub live: bool,
    /// The live preview line: "Starting", "gemini-4-live · 1 fps", or how
    /// long it has been listening.
    pub live_detail: Option<String>,
    /// Why the brain ended Live (`live.state` on=false with an error).
    pub live_error: Option<String>,
    /// Why Live cannot start or stopped (local-only speech, missing
    /// disclosure, the microphone could not open).
    pub live_note: Option<String>,
    /// Speech-to-text stays on this PC: Live is refused while it is so.
    pub voice_stays_local: bool,
    /// The talk key shown in the Ask window (`talk_key`).
    pub talk_key: Shortcut,
    /// The latest voice problem (silence, a busy microphone, a missing key,
    /// a missing speech model, ...), shown until the next talk or task.
    pub voice_note: Option<String>,
    /// Task history, newest first (at most 200), for Now, Recent and the
    /// History window.
    pub history: Vec<TaskRecord>,
    /// Whether memory is on (Set up…), and what it remembers: recent tasks
    /// and stated preferences, newest first. Inspectable and clearable
    /// there; only a short summary goes to the planner (`memory.set`).
    pub memory_on: bool,
    pub memory_tasks: Vec<String>,
    pub memory_preferences: Vec<String>,
}

impl Status {
    /// The task the Ask window shows as Now: the active one, if any.
    pub fn current_task(&self) -> Option<&TaskRecord> {
        self.history.iter().find(|t| t.state == "active")
    }

    /// The latest finished tasks (at most 3), newest first, for Recent.
    pub fn recent_tasks(&self) -> Vec<&TaskRecord> {
        self.history.iter().filter(|t| t.state != "active").take(3).collect()
    }
}

impl Status {
    pub fn initial(settings: Settings) -> Self {
        if settings.onboarded {
            Status {
                phase: Phase::Starting,
                demo: settings.demo,
                brain: BrainState::NotStarted,
                mode: if settings.demo { Mode::DryRun } else { settings.mode },
                confirm: None,
                line: if settings.demo {
                    "Starting Demo".into()
                } else {
                    "Starting".into()
                },
                task: String::new(),
                answer: String::new(),
                error: None,
                last_request: None,
                brain_note: None,
                sharing: String::new(),
                listening: false,
                live: false,
                live_detail: None,
                live_error: None,
                live_note: None,
                voice_stays_local: settings.voice_stays_local(),
                talk_key: settings.talk_key,
                voice_note: None,
                history: Vec::new(),
                memory_on: settings.memory,
                memory_tasks: Vec::new(),
                memory_preferences: Vec::new(),
            }
        } else {
            Status {
                phase: Phase::Onboarding,
                demo: false,
                brain: BrainState::NotStarted,
                mode: settings.mode,
                confirm: None,
                line: "First launch: choose Try Demo or Continue".into(),
                task: String::new(),
                answer: String::new(),
                error: None,
                last_request: None,
                brain_note: None,
                sharing: String::new(),
                listening: false,
                live: false,
                live_detail: None,
                live_error: None,
                live_note: None,
                voice_stays_local: settings.voice_stays_local(),
                talk_key: settings.talk_key,
                voice_note: None,
                history: Vec::new(),
                memory_on: settings.memory,
                memory_tasks: Vec::new(),
                memory_preferences: Vec::new(),
            }
        }
    }

    pub fn can_ask(&self) -> bool {
        !matches!(
            self.phase,
            Phase::Onboarding | Phase::Starting | Phase::Running
        )
    }

    pub fn can_retry(&self) -> bool {
        (self.last_request.is_some() || matches!(self.phase, Phase::Error | Phase::Stopped))
            && !matches!(
                self.phase,
                Phase::Onboarding | Phase::Starting | Phase::Running
            )
    }

    pub fn can_stop(&self) -> bool {
        matches!(self.phase, Phase::Starting | Phase::Running)
    }

    pub fn menu_status(&self) -> String {
        if let Some(c) = &self.confirm {
            return format!(
                "Confirm: {} ({} s · Now or Cancel)",
                one_line(&c.summary, 60),
                c.remaining_s
            );
        }
        let base = if self.sharing.is_empty() {
            format!("Status: {}", one_line(&self.line, 80))
        } else {
            format!("Status: {} · {}", one_line(&self.line, 80), one_line(&self.sharing, 120))
        };
        let base = if self.live {
            format!(
                "{base} · Live: {}",
                one_line(self.live_detail.as_deref().unwrap_or("Listening and watching"), 80)
            )
        } else if let Some(note) = self.live_error.as_ref().or(self.live_note.as_ref()) {
            format!("{base} · Live off: {}", one_line(note, 80))
        } else {
            base
        };
        match &self.voice_note {
            Some(note) => format!("{base} · Voice: {}", one_line(note, 80)),
            None => base,
        }
    }

    pub fn tray_tip(&self) -> String {
        if let Some(c) = &self.confirm {
            return format!("Freefall — confirm: {} ({} s)", one_line(&c.summary, 80), c.remaining_s);
        }
        let base = if self.sharing.is_empty() {
            format!("Freefall — {}", one_line(&self.line, 100))
        } else {
            format!("Freefall — {} · {}", one_line(&self.line, 100), one_line(&self.sharing, 100))
        };
        let base = if self.live {
            format!(
                "{base} · Live: {}",
                one_line(self.live_detail.as_deref().unwrap_or("Listening and watching"), 80)
            )
        } else if let Some(note) = self.live_error.as_ref().or(self.live_note.as_ref()) {
            format!("{base} · Live off: {}", one_line(note, 80))
        } else {
            base
        };
        match &self.voice_note {
            Some(note) => format!("{base} · {}", one_line(note, 80)),
            None => base,
        }
    }

    /// The mode line of the status window and the Ask summary.
    pub fn mode_label(&self) -> &'static str {
        if self.demo {
            return "Demo (no key, no network; dry run)";
        }
        match self.mode {
            Mode::DryRun => "Dry run",
            Mode::Background => "Background",
            Mode::Drive => "Drive (real pointer and keyboard)",
            Mode::Guide => "Guide (never acts)",
        }
    }

    /// The status window and the Ask window's result area.
    pub fn summary(&self) -> String {
        let mut out = format!(
            "Status: {}\nMode: {}\nBrain: {}\n",
            one_line(&self.line, 200),
            self.mode_label(),
            self.brain.label(),
        );
        if let Some(c) = &self.confirm {
            out.push_str(&format!(
                "Confirm: {} ({} s left; Now or Cancel, else it is not done)\n",
                one_line(&c.summary, 200),
                c.remaining_s
            ));
        }
        if !self.sharing.is_empty() {
            out.push_str(&format!("Sharing: {}\n", one_line(&self.sharing, 300)));
        }
        if self.live {
            out.push_str(&format!(
                "Live: {}\n",
                one_line(self.live_detail.as_deref().unwrap_or("Listening and watching"), 300)
            ));
        } else if let Some(note) = self.live_error.as_ref().or(self.live_note.as_ref()) {
            out.push_str(&format!("Live: off ({})\n", one_line(note, 500)));
        } else if self.voice_stays_local {
            out.push_str("Live: Voice stays on this PC: Live is off\n");
        }
        let microphone = if self.live {
            "Microphone: on (Live)"
        } else if self.listening {
            "Microphone: on (talk)"
        } else {
            "Microphone: off"
        };
        out.push_str(&format!("{microphone}\n"));
        if let Some(note) = &self.brain_note {
            out.push_str(&format!("Note: {}\n", one_line(note, 500)));
        }
        if let Some(note) = &self.voice_note {
            out.push_str(&format!("Voice: {}\n", one_line(note, 400)));
        }
        if let Some(request) = &self.last_request {
            out.push_str(&format!("Last request: {}\n", one_line(request, 400)));
        }
        if !self.task.is_empty() && self.last_request.as_deref() != Some(self.task.as_str()) {
            out.push_str(&format!("Task: {}\n", one_line(&self.task, 400)));
        }
        if !self.answer.is_empty() {
            out.push_str("Answer:\n");
            let answer = self.answer.trim();
            let mut end = answer.len().min(1200);
            while !answer.is_char_boundary(end) {
                end -= 1;
            }
            out.push_str(&answer[..end]);
            if !out.ends_with('\n') {
                out.push('\n');
            }
        }
        if let Some(error) = &self.error {
            out.push_str(&format!("Error: {}\n", one_line(error, 600)));
        }
        out
    }
}

fn one_line(text: &str, max_chars: usize) -> String {
    let flat: String = text.split_whitespace().collect::<Vec<_>>().join(" ");
    let mut end = flat.len().min(max_chars);
    while !flat.is_char_boundary(end) {
        end -= 1;
    }
    if flat.len() > end {
        format!("{}…", &flat[..end.saturating_sub(1)])
    } else {
        flat
    }
}

#[allow(clippy::large_enum_variant)]
#[derive(Debug, Clone, PartialEq)]
pub enum Command {
    Start {
        demo: bool,
        initial: Option<String>,
        settings: Settings,
        keys: Vec<(String, String)>,
    },
    Ask(String),
    Retry,
    Stop,
    /// Now (true) or Cancel (false) on the confirmation the page is showing.
    Confirm(bool),
    /// Turn the always-on Live session on or off.
    Live(bool),
    /// Clear every remembered task and preference (Set up… > Memory).
    ClearMemory,
    /// Replay a stored title in Dry-run: `replay: true`, so the brain
    /// starts it as a model task and memory never stores it again.
    Replay(String),
    Quit,
}

/// Builds a session's backends: `demo` (the fake ones), background mode
/// (no focus-stealing UI Automation actions) and the opt-in web DOM
/// perception path (the bound browser or Electron page).
pub type BackendsFactory = fn(bool, bool, bool) -> Result<Backends, String>;
pub type BrainLauncher = fn(&BrainCommand) -> Result<Child, String>;
/// Finds the running app instance for the Private app picker: the topmost
/// visible window whose executable is that name (pid plus start time).
pub type PickTarget = fn(&str) -> Option<TargetBinding>;
/// Returns the user-input monitor's `drain` closure. It is created on the
/// worker thread and moves into the session, which owns it. The talk key
/// chord is filtered out with the key the session uses.
pub type MonitorFactory = fn(Shortcut) -> Result<Box<dyn FnMut() -> Vec<UserEvent>>, String>;
/// Whether the talk keys of that shortcut are held now (GetAsyncKeyState).
pub type TalkPoll = fn(Shortcut) -> bool;

/// The tray app's handle to the worker thread.
pub struct Worker {
    tx: Sender<Command>,
    rx: Receiver<Status>,
    stop: Arc<AtomicBool>,
    quit: Arc<AtomicBool>,
    join: Option<JoinHandle<()>>,
}

impl Worker {
    // The session needs the whole launch: the first status, the settings the
    // user picked, the keys for the brain it starts, and where it lives.
    #[allow(clippy::too_many_arguments)]
    pub fn start(
        initial: Status,
        settings: Settings,
        keys: Vec<(String, String)>,
        exe: PathBuf,
        log: PathBuf,
        backends: BackendsFactory,
        launch: BrainLauncher,
        monitor: Option<MonitorFactory>,
        pick: PickTarget,
        talk: Option<TalkPoll>,
    ) -> Worker {
        let (cmd_tx, cmd_rx) = mpsc::channel();
        let (status_tx, status_rx) = mpsc::channel();
        let stop = Arc::new(AtomicBool::new(false));
        let quit = Arc::new(AtomicBool::new(false));
        let thread_stop = stop.clone();
        let thread_quit = quit.clone();
        let join = thread::Builder::new()
            .name("freefall-tray-session".into())
            .spawn(move || {
                let demo = initial.demo;
                let history_path = history::default_history_path();
                let book = TaskBook::load(&history_path);
                let memory = MemoryStore::new(history::default_memory_path());
                let mut status = initial;
                status.history = book.tasks.clone();
                status.memory_on = settings.memory;
                status.memory_tasks = memory.contents.tasks.iter().map(|e| e.text.clone()).collect();
                status.memory_preferences = memory.contents.preferences.iter().map(|e| e.text.clone()).collect();
                let mut w = Session {
                    tx: status_tx,
                    rx: cmd_rx,
                    stop: thread_stop,
                    quit: thread_quit,
                    exe,
                    log,
                    backends,
                    launch,
                    monitor,
                    pick,
                    talk,
                    demo,
                    settings,
                    keys,
                    status,
                    task: TaskRunner::default(),
                    client: None,
                    current: None,
                    awaiting: false,
                    published: None,
                    state_sent: Instant::now(),
                    live_wanted: false,
                    book,
                    history_path,
                    memory,
                    remembered_ids: HashSet::new(),
                    command_lines: HashMap::new(),
                    confirm_started: HashMap::new(),
                    results_seen: 0,
                    replay_next: false,
                    lists_dirty: false,
                };
                w.run();
            })
            .ok();
        Worker {
            tx: cmd_tx,
            rx: status_rx,
            stop,
            quit,
            join,
        }
    }

    pub fn statuses(&self) -> &Receiver<Status> {
        &self.rx
    }

    pub fn start_session(&self, demo: bool, initial: Option<String>, settings: Settings, keys: Vec<(String, String)>) {
        let _ = self.tx.send(Command::Start {
            demo,
            initial,
            settings,
            keys,
        });
    }

    pub fn ask(&self, text: &str) {
        let text = text.trim();
        if !text.is_empty() {
            let _ = self.tx.send(Command::Ask(text.to_string()));
        }
    }

    pub fn retry(&self) {
        let _ = self.tx.send(Command::Retry);
    }

    /// Now (true) or Cancel (false) from the confirmation prompt.
    pub fn answer_confirm(&self, approved: bool) {
        let _ = self.tx.send(Command::Confirm(approved));
    }

    /// Turn Live on or off from the popover's Live switch.
    pub fn live(&self, on: bool) {
        let _ = self.tx.send(Command::Live(on));
    }

    /// Clear every remembered task and preference, and tell the brain.
    pub fn clear_memory(&self) {
        let _ = self.tx.send(Command::ClearMemory);
    }

    /// Replay a stored History title in Dry-run (never remembered again).
    pub fn replay(&self, text: &str) {
        let text = text.trim();
        if !text.is_empty() {
            let _ = self.tx.send(Command::Replay(text.to_string()));
        }
    }

    pub fn stop_task(&self) {
        self.stop.store(true, Ordering::SeqCst);
        let _ = self.tx.send(Command::Stop);
    }

    /// Stop the worker and the brain it started; safe to call from the UI on
    /// Quit. A brain someone else started is never touched.
    pub fn quit(&mut self) {
        if self.join.is_none() {
            return;
        }
        self.quit.store(true, Ordering::SeqCst);
        self.stop.store(true, Ordering::SeqCst);
        let _ = self.tx.send(Command::Quit);
        if let Some(j) = self.join.take() {
            let _ = j.join();
        }
    }
}

impl Drop for Worker {
    fn drop(&mut self) {
        self.quit();
    }
}

#[derive(Default)]
struct TaskRunner {
    child: Option<Child>,
    stdin: Option<ChildStdin>,
    url: Option<String>,
    state: BrainState,
}

impl TaskRunner {
    fn owned(&self) -> bool {
        self.child.is_some()
    }

    fn stop_child(&mut self) {
        if let Some(stdin) = self.stdin.take() {
            drop(stdin); // the brain's exit-with-app watch sees EOF
        }
        if let Some(mut child) = self.child.take() {
            let deadline = Instant::now() + Duration::from_secs(3);
            loop {
                match child.try_wait() {
                    Ok(Some(_)) => break,
                    Ok(None) if Instant::now() < deadline => {
                        thread::sleep(Duration::from_millis(50));
                    }
                    _ => {
                        let _ = child.kill();
                        let _ = child.wait();
                        break;
                    }
                }
            }
        }
        if self.state == BrainState::Owned {
            self.state = BrainState::Stopped;
        }
        self.url = None;
    }

    /// A child we started that has exited is an error the next Retry restarts.
    fn child_alive(&mut self) -> bool {
        let exited = match self.child.as_mut() {
            Some(child) => matches!(child.try_wait(), Ok(Some(_))),
            None => false,
        };
        if exited {
            self.child = None;
            self.stdin = None;
            self.state = BrainState::Stopped;
            self.url = None;
            return false;
        }
        true
    }
}

struct Session {
    tx: Sender<Status>,
    rx: Receiver<Command>,
    stop: Arc<AtomicBool>,
    quit: Arc<AtomicBool>,
    exe: PathBuf,
    log: PathBuf,
    backends: BackendsFactory,
    launch: BrainLauncher,
    monitor: Option<MonitorFactory>,
    pick: PickTarget,
    talk: Option<TalkPoll>,
    demo: bool,
    /// The provider, decider and speech to text picked in setup.
    settings: Settings,
    /// Keys from the Windows Credential Manager: they reach only the brain
    /// this app starts, never an external one.
    keys: Vec<(String, String)>,
    status: Status,
    task: TaskRunner,
    client: Option<Client<WsTransport>>,
    current: Option<String>,
    awaiting: bool,
    published: Option<Status>,
    /// When `client.state` last went out (every half second when it changed).
    state_sent: Instant,
    /// The user wants Live on, including across a reconnect (settings or
    /// scope change). Cleared by turning Live off, a failed start or a lost
    /// connection.
    live_wanted: bool,
    /// Task history (newest first) and where it is saved.
    book: TaskBook,
    history_path: PathBuf,
    /// The user's local memory, stored on this PC; sent with memory.set.
    memory: MemoryStore,
    /// Task ids of this brain session already recorded in memory.
    remembered_ids: HashSet<String>,
    /// The line of each command the brain sent, for its step.
    command_lines: HashMap<String, String>,
    /// When a confirmation for a command started (its wait inside Act).
    confirm_started: HashMap<String, f64>,
    /// How many CommandResults were already recorded as steps.
    results_seen: usize,
    /// The next request is a History replay (`replay: true`).
    replay_next: bool,
    /// The status's history or memory lists changed and must be refreshed.
    lists_dirty: bool,
}

impl Session {
    fn run(&mut self) {
        loop {
            if self.quit.load(Ordering::SeqCst) {
                break;
            }
            if self.stop.load(Ordering::SeqCst) {
                self.stop_task();
            }
            while let Ok(cmd) = self.rx.try_recv() {
                if !self.command(cmd) {
                    self.shutdown();
                    return;
                }
            }
            // Push to talk (never in Demo, whose fake backends post
            // nothing): while the talk keys are held the microphone's
            // chunks go to the brain; releasing sends the release pointer.
            // In an idle stopped session, holding them connects again.
            let held = !self.demo && self.talk.is_some_and(|f| f(self.settings.talk_key));
            if held
                && self.client.is_none()
                && self.status.phase != Phase::Starting
                && self.ensure_connected()
                && self.status.phase != Phase::Running
            {
                self.status.phase = Phase::Ready;
                self.status.line = "Ready".into();
            }
            let talk = self.client.as_mut().map(|c| c.poll_talk(held));
            if let Some(Err(e)) = talk {
                self.set_error("Brain connection lost", e);
            }
            // Live: microphone chunks (media kind 2, never input.audio.end)
            // and changed screen frames go to the live model while it is on.
            let live = self.client.as_mut().map(|c| c.poll_live());
            if let Some(Err(e)) = live {
                self.set_error("Brain connection lost", e);
            }
            if self.client.is_some() {
                self.step_connected();
                if self.client.is_some() {
                    self.sync_results();
                }
            } else {
                match self.rx.recv_timeout(Duration::from_millis(100)) {
                    Ok(cmd) => {
                        if !self.command(cmd) {
                            self.shutdown();
                            return;
                        }
                    }
                    Err(mpsc::RecvTimeoutError::Timeout) => {}
                    Err(mpsc::RecvTimeoutError::Disconnected) => break,
                }
            }
            // The voice state: listening while the talk keys are held,
            // and a voice problem the status has not shown yet.
            self.sync_voice();
            // The Live preview: on, its detail line, or why it stopped.
            self.sync_live();
            // Clicks on the overlay (Copy, Insert, dismiss) and its next frame
            // (drawings, the companion's animation, Guide's pointer).
            let overlay_err = self.client.as_mut().and_then(|c| c.poll_overlay().err());
            if let Some(e) = overlay_err {
                self.set_error("Brain connection lost", e);
            }
            if let Some(client) = self.client.as_mut() {
                client.refresh_overlay();
            }
            // The confirmation prompt (Now/Cancel, its countdown) and the
            // pointer, held keys and frontmost app for instant commands.
            self.sync_confirm();
            self.sync_state();
            self.publish();
        }
        self.shutdown();
    }

    fn shutdown(&mut self) {
        self.client = None;
        self.task.stop_child();
        self.task.state = BrainState::Stopped;
        self.status.brain = BrainState::Stopped;
        self.status.confirm = None;
        self.status.listening = false;
        self.status.voice_note = None;
        self.live_wanted = false;
        self.status.live = false;
        self.status.live_detail = None;
        self.status.live_error = None;
        self.status.live_note = None;
        self.publish();
    }

    /// Keep the tray's Live preview in step with the live session: on and
    /// its detail while it runs, off with the reason when the brain or the
    /// microphone ended it. A loss turns the switch off so the next toggle
    /// starts a fresh live session.
    fn sync_live(&mut self) {
        let Some(client) = self.client.as_ref() else {
            if self.status.live && !self.live_wanted {
                self.status.live = false;
                self.status.live_detail = None;
            }
            return;
        };
        if client.live() {
            self.status.live = true;
            self.status.live_detail = client.live_detail().map(str::to_string);
            self.status.live_error = None;
            self.status.live_note = None;
            if self.status.phase == Phase::Ready
                && matches!(self.status.line.as_str(), "Ready" | "Starting")
            {
                self.status.line = "Listening".into();
            }
            return;
        }
        let was = self.status.live;
        if self.live_wanted || was {
            self.live_wanted = false;
            self.status.live = false;
            self.status.live_detail = None;
            if self.status.phase == Phase::Ready && self.status.line == "Listening" {
                self.status.line = "Ready".into();
            }
            self.status.live_error = client.live_error().map(str::to_string);
            if self.status.live_error.is_none()
                && let Some(note) = self.status.voice_note.clone()
            {
                // The microphone failed part way: show the reason in the
                // Live row too (the voice line keeps it as well).
                self.status.live_note = Some(note);
            }
        } else if client.live_error().is_some() {
            self.status.live_error = client.live_error().map(str::to_string);
        }
    }

    /// Why Live may not start now, as the missing companies, or None when
    /// the disclosure covers everyone (Demo's scripted live model sends
    /// nothing, so it needs nobody).
    fn live_consent_missing(&self) -> Option<Vec<String>> {
        if self.demo {
            return None;
        }
        let recips = self.settings.recipients_for(true);
        let accepted = self
            .settings
            .accepted
            .as_ref()
            .map(|list| list.iter().cloned().collect());
        let consent = sharing::Consent { accepted };
        if consent.covers(&recips) {
            return None;
        }
        let missing = if consent.accepted.is_some() {
            consent.unaccepted(&recips)
        } else {
            recips
        };
        Some(missing)
    }

    /// Start Live on the connected client (the microphone opens first; a
    /// microphone that cannot open leaves the session up with the reason).
    fn start_live_now(&mut self) {
        let Some(client) = self.client.as_mut() else {
            return;
        };
        let spec = self.settings.live_spec();
        match client.start_live(&spec) {
            Ok(()) => {
                self.status.live = true;
                self.status.live_detail = Some("Starting".into());
                self.status.live_error = None;
                self.status.live_note = None;
            }
            Err(e) => {
                self.live_wanted = false;
                self.status.live = false;
                self.status.live_detail = None;
                self.status.live_note = Some(e);
            }
        }
        self.publish();
    }

    /// Stop Live: `live.stop` goes to the brain, the microphone closes and
    /// queued live voice is dropped.
    fn stop_live_now(&mut self, notify: bool) {
        self.live_wanted = false;
        if let Some(client) = self.client.as_mut() {
            client.stop_live(notify);
        }
        self.status.live = false;
        self.status.live_detail = None;
        self.status.live_error = None;
        self.status.live_note = None;
        if self.status.phase == Phase::Ready && self.status.line == "Listening" {
            self.status.line = "Ready".into();
        }
    }

    /// The voice state after the microphone and the brain's messages:
    /// `listening` while the talk keys are held, the "Listening"/"Thinking"
    /// line when idle, and a voice problem taken once from the session
    /// (silence, a busy microphone, a busy task, a missing key, a missing
    /// speech model). While a task runs its line stays; the note is shown
    /// beside it.
    fn sync_voice(&mut self) {
        let Some(client) = self.client.as_mut() else {
            self.status.listening = false;
            return;
        };
        let talking = client.talking();
        let note = client.take_voice_note();
        let was = self.status.listening;
        self.status.listening = talking;
        if talking {
            self.status.voice_note = None;
            if !was && self.status.phase != Phase::Running {
                self.status.line = "Listening".into();
            }
        } else if was && self.status.phase != Phase::Running {
            self.status.line = "Thinking".into();
        }
        if let Some(line) = note {
            self.status.voice_note = Some(line.clone());
            if self.status.phase != Phase::Running {
                self.status.line = line;
            }
        }
    }

    fn publish(&mut self) {
        if self.lists_dirty {
            self.sync_lists();
            self.lists_dirty = false;
        }
        self.status.voice_stays_local = self.settings.voice_stays_local();
        // While Live is on the Live model's company receives data too; while
        // a task, the talk keys or Live are active, the scope line is active.
        let active = self.status.phase == Phase::Running || self.status.live || self.status.listening;
        self.status.sharing = self.settings.scope_title_for(active, self.status.live);
        if self.published.as_ref() != Some(&self.status) {
            let _ = self.tx.send(self.status.clone());
            self.published = Some(self.status.clone());
        }
    }

    /// Copy the history and memory into the status the windows show.
    fn sync_lists(&mut self) {
        self.status.history = self.book.tasks.clone();
        self.status.memory_on = self.settings.memory;
        self.status.memory_tasks = self.memory.contents.tasks.iter().map(|e| e.text.clone()).collect();
        self.status.memory_preferences = self.memory.contents.preferences.iter().map(|e| e.text.clone()).collect();
    }

    /// The brain session id, when connected: task and command ids belong
    /// to one brain run.
    fn brain_session(&self) -> Option<String> {
        self.client.as_ref().and_then(|c| c.session.clone())
    }

    /// Send the planner context: the memory when on, else "" (clears the
    /// brain's memory and its earlier tasks of this session).
    fn send_memory(&mut self) {
        let text = if self.settings.memory { self.memory.context() } else { String::new() };
        if let Some(client) = self.client.as_mut() {
            let _ = client.set_memory(&text);
        }
    }

    /// Clear every remembered task and preference, save, and tell the brain.
    fn clear_memory_now(&mut self) {
        self.memory.clear();
        self.send_memory();
        self.lists_dirty = true;
        self.publish();
    }

    /// Record the completed commands whose results arrived since the last
    /// call as steps of the active task, then save the history.
    fn sync_results(&mut self) {
        let Some(client) = self.client.as_ref() else {
            return;
        };
        if client.results.len() <= self.results_seen {
            return;
        }
        let session = client.session.clone();
        let results: Vec<freefall_client_core::protocol::CommandResult> =
            client.results[self.results_seen..].to_vec();
        self.results_seen = client.results.len();
        let mut changed = false;
        for r in results {
            let line = self.command_lines.remove(&r.cmd_id).unwrap_or_default();
            let via = r
                .observed
                .as_ref()
                .and_then(|o| o.get("via"))
                .and_then(|v| v.as_str())
                .unwrap_or("");
            let mut step = Step::new(&r.cmd_id, &line, r.ok, via);
            if let Some(w) = self.confirm_started.remove(&r.cmd_id) {
                step.waited_ms = Some((history::now_ms() - w).max(0.0));
            }
            if self.book.record(step, session.as_deref()) {
                changed = true;
            }
        }
        if changed {
            self.book.save(&self.history_path);
            self.lists_dirty = true;
        }
    }

    fn set_error(&mut self, line: &str, error: String) {
        self.status.phase = Phase::Error;
        self.status.line = line.into();
        self.status.error = Some(error);
        self.status.confirm = None;
        self.status.listening = false;
        self.status.voice_note = None;
        self.live_wanted = false;
        self.status.live = false;
        self.status.live_detail = None;
        self.status.live_error = None;
        self.status.live_note = None;
        self.client = None;
        self.current = None;
        self.awaiting = false;
    }

    /// Returns false on Quit.
    fn command(&mut self, cmd: Command) -> bool {
        match cmd {
            Command::Start { demo, initial, settings, keys } => {
                let changed = settings != self.settings || demo != self.demo || keys != self.keys;
                if self.client.is_some() && initial.is_none() && !changed {
                    return true;
                }
                let was_live = self.live_wanted || (self.status.live && self.client.is_some());
                if changed && self.client.is_some() {
                    // A new model, decider or keys (Set up… again): the brain
                    // is restarted with them; a child the app started is
                    // stopped first, a brain someone else started is kept.
                    self.stop_task();
                    self.task.stop_child();
                    self.client = None;
                }
                self.demo = demo;
                self.settings = settings;
                self.status.talk_key = self.settings.talk_key;
                self.lists_dirty = true;
                self.keys = keys;
                self.status.demo = demo;
                self.status.mode = if demo { Mode::DryRun } else { self.settings.mode };
                self.status.confirm = None;
                self.status.brain_note = None;
                self.status.error = None;
                self.status.listening = false;
                self.status.voice_note = None;
                // A reconnect keeps Live on, unless local-only speech is now
                // picked or Live's company is no longer accepted.
                let resume_live = was_live
                    && !self.settings.voice_stays_local()
                    && self.live_consent_missing().is_none();
                self.live_wanted = resume_live;
                self.status.live = resume_live;
                self.status.live_detail = resume_live.then(|| "Starting".into());
                self.status.live_error = None;
                self.status.live_note = None;
                self.status.answer.clear();
                self.status.task.clear();
                self.status.last_request = initial.clone();
                self.current = None;
                self.awaiting = false;
                self.begin(initial);
                true
            }
            Command::Ask(text) => {
                if self.client.is_some() && matches!(self.status.phase, Phase::Running) {
                    self.status.line = "A task is running. Press Stop first.".into();
                    return true;
                }
                // A stopped/failed session reconnects on the next Ask.
                self.status.error = None;
                self.status.voice_note = None;
                self.status.answer.clear();
                self.status.task = text.clone();
                self.status.last_request = Some(text.clone());
                self.current = None;
                self.awaiting = false;
                self.begin(Some(text));
                true
            }
            Command::Retry => {
                if matches!(self.status.phase, Phase::Running | Phase::Starting) {
                    return true;
                }
                let request = self.status.last_request.clone();
                self.status.error = None;
                self.status.voice_note = None;
                self.status.answer.clear();
                self.current = None;
                self.awaiting = false;
                if let Some(text) = &request {
                    self.status.task = text.clone();
                }
                self.begin(request);
                true
            }
            Command::Stop => {
                // The UI sets the flag too; clear it after handling so the
                // next Ask or Retry is not stopped before it starts.
                self.stop_task();
                true
            }
            Command::ClearMemory => {
                self.clear_memory_now();
                true
            }
            Command::Replay(text) => {
                // History replays a stored title, which may have been
                // written by the model or Live: it runs in Dry-run with
                // replay: true, so the brain never remembers it again.
                if matches!(self.status.phase, Phase::Running) {
                    self.stop_task();
                }
                self.client = None; // a fresh session with Dry-run mode
                self.settings.mode = Mode::DryRun;
                self.status.mode = Mode::DryRun;
                self.status.error = None;
                self.status.voice_note = None;
                self.status.answer.clear();
                self.status.task = text.clone();
                self.status.last_request = Some(text.clone());
                self.current = None;
                self.awaiting = false;
                self.replay_next = true;
                self.begin(Some(text));
                true
            }
            Command::Confirm(approved) => {
                if let Some(client) = self.client.as_mut() {
                    // A reply that fails to send is reported by the next pump
                    // (the brain connection is gone).
                    let _ = client.answer_confirm(approved);
                }
                self.status.confirm = None;
                true
            }
            Command::Live(on) => {
                if !on {
                    self.stop_live_now(true);
                    self.publish();
                    return true;
                }
                if self.status.live || self.live_wanted {
                    return true;
                }
                // Live streams the microphone to its model: refused while
                // local-only speech is picked, before anything is sent.
                if self.settings.voice_stays_local() {
                    self.live_wanted = false;
                    self.status.live = false;
                    self.status.live_detail = None;
                    self.status.live_error = None;
                    self.status.live_note = Some("Voice stays on this PC: Live is off".into());
                    self.publish();
                    return true;
                }
                // The Live model's company must be accepted first: no audio
                // or frame before it is.
                if let Some(missing) = self.live_consent_missing() {
                    self.live_wanted = false;
                    self.status.live = false;
                    self.status.live_detail = None;
                    self.status.live_error = None;
                    self.status.live_note = Some(if missing.is_empty() {
                        "Accept the disclosure first.".into()
                    } else {
                        format!("Accept the disclosure for {} first.", sharing::list_names(&missing))
                    });
                    self.publish();
                    return true;
                }
                self.live_wanted = true;
                self.status.live = true;
                self.status.live_detail = Some("Starting".into());
                self.status.live_error = None;
                self.status.live_note = None;
                self.status.voice_note = None;
                self.publish();
                if self.client.is_some() {
                    self.start_live_now();
                } else {
                    // A stopped or failed session connects first, then starts
                    // Live; a failure turns Live off and closes the mic.
                    self.begin(None);
                }
                true
            }
            Command::Quit => false,
        }
    }

    /// Refresh the confirmation prompt: a countdown that ran out is denied
    /// by the client (never left to the brain's own timeout), and the page
    /// shows the whole seconds left.
    fn sync_confirm(&mut self) {
        let Some(client) = self.client.as_mut() else {
            self.status.confirm = None;
            return;
        };
        let _ = client.expire_confirm();
        self.status.confirm = match (client.pending_confirm(), client.confirm_remaining()) {
            (Some(p), Some(left)) => Some(ConfirmPrompt {
                summary: one_line(&p.summary, 120),
                remaining_s: left.ceil() as u32,
            }),
            _ => None,
        };
    }

    /// Send `client.state` (held keys, the frontmost target and the pointer)
    /// every half second when it changed: the brain needs it for instant
    /// commands (`scroll`, `click` at the pointer) and for Private mode's
    /// "the shared app is in front" check.
    fn sync_state(&mut self) {
        if self.state_sent.elapsed() < Duration::from_millis(500) {
            return;
        }
        self.state_sent = Instant::now();
        if let Some(client) = self.client.as_mut()
            && let Err(e) = client.publish_state()
        {
            self.set_error("Brain connection lost", e);
        }
    }

    fn stop_task(&mut self) {
        self.stop.store(false, Ordering::SeqCst);
        if self.status.phase == Phase::Stopped && self.current.is_none() {
            return; // the flag and the Stop command name the same press
        }
        let finish = if self.status.phase == Phase::Running {
            self.current.clone()
        } else {
            None
        };
        if let Some(id) = finish {
            let sent = match self.client.as_mut() {
                Some(client) => client.finish_task(&id).is_ok(),
                None => false,
            };
            if !sent {
                self.client = None; // closing the session cancels the brain's job
            }
        } else {
            self.client = None; // no active task id: closing cancels pending work
        }
        if self.client.is_none() {
            // Closing the session closed the microphone too: Live is off
            // (no microphone left streaming with audio going nowhere).
            self.live_wanted = false;
            self.status.live = false;
            self.status.live_detail = None;
            self.status.live_error = None;
            self.status.live_note = None;
        }
        self.current = None;
        self.awaiting = false;
        self.status.phase = Phase::Stopped;
        self.status.line = "Stopped".into();
        self.status.error = None;
        self.status.confirm = None;
        self.status.listening = false;
        self.status.voice_note = None;
        self.status.answer.clear();
        self.status.brain = self.task.state;
    }

    fn begin(&mut self, request: Option<String>) {
        self.status.phase = Phase::Starting;
        self.status.line = if request.is_some() {
            "Connecting".into()
        } else {
            "Starting the brain".into()
        };
        self.status.brain = self.task.state;
        self.publish();
        if !self.ensure_connected() {
            return;
        }
        if self.stop.load(Ordering::SeqCst) || self.quit.load(Ordering::SeqCst) {
            self.stop_task();
            return;
        }
        match request {
            None => {
                self.status.phase = Phase::Ready;
                self.status.line = "Ready".into();
                self.publish();
            }
            Some(request) => self.send_request(request),
        }
    }

    fn ensure_connected(&mut self) -> bool {
        if self.client.is_some() {
            return true;
        }
        if !self.ensure_brain() {
            return false;
        }
        let Some(url) = self.task.url.clone() else {
            self.set_error("No brain address", "the brain started without a loopback address".into());
            return false;
        };
        if self.stop.load(Ordering::SeqCst) || self.quit.load(Ordering::SeqCst) {
            return false;
        }
        let transport = match WsTransport::connect(&url, Duration::from_secs(5)) {
            Ok(t) => t,
            Err(e) => {
                self.set_error("Brain connection failed", e);
                return false;
            }
        };
        if self.stop.load(Ordering::SeqCst) || self.quit.load(Ordering::SeqCst) {
            return false;
        }
        let mut cfg = ClientConfig::new(CLIENT_NAME);
        // The demo is always a dry run; the desktop's mode is the user's
        // choice, and Drive without its opt-in is refused (never Dry-run).
        let mode = if self.demo {
            Mode::DryRun
        } else {
            match self.settings.input_mode() {
                Ok(m) => m,
                Err(e) => {
                    self.set_error("Cannot use Drive mode", e);
                    return false;
                }
            }
        };
        let backends = match (self.backends)(self.demo, mode == Mode::Background, self.settings.web_dom) {
            Ok(b) => b,
            Err(e) => {
                self.set_error("Freefall could not start its backends", e);
                return false;
            }
        };
        cfg.mode = mode;
        cfg.drive_consent = self.settings.drive_consent;
        cfg.confirm = self.settings.confirm_policy();
        cfg.confirm_countdown = self.settings.countdown as f64;
        cfg.pointer_speed = self.settings.pointer_speed;
        cfg.drawings = self.settings.drawings;
        cfg.drawings_visible = self.settings.drawings_visible;
        cfg.ocr = self.settings.ocr;
        cfg.set_of_mark = self.settings.set_of_mark;
        cfg.voice = self.settings.voice;
        cfg.voice_engine = self.settings.voice_engine.as_str().into();
        cfg.voice_name = self.settings.voice_name.clone();
        cfg.microphone = self.settings.microphone.clone();
        match self.scope() {
            Ok(scope) => cfg.scope = scope,
            Err(e) => {
                self.set_error("Cannot share that app", e);
                return false;
            }
        }
        // Background acts through the bound app's own windows: it needs a
        // Private app (never quietly falls back to the whole screen).
        if mode == Mode::Background && cfg.scope.binding().is_none() {
            self.set_error(
                "Background needs a target app",
                "choose a Private app in Set up… first; Background posts to that app's own windows".into(),
            );
            return false;
        }
        self.status.mode = mode;
        let mut client = Client::new(cfg, transport, backends);
        if !self.demo
            && let Some(factory) = self.monitor
        {
            // The real client watches for Esc twice and user takeover. The
            // Demo's fake backends post nothing, so it needs no input hooks.
            match factory(self.settings.talk_key) {
                Ok(drain) => client.set_user_monitor(drain),
                Err(e) => {
                    self.set_error("Freefall could not watch for Esc twice", e);
                    return false;
                }
            }
        }
        if let Err(e) = client.start(Duration::from_secs(5)) {
            self.set_error("Brain did not answer", e);
            return false;
        }
        if self.stop.load(Ordering::SeqCst) || self.quit.load(Ordering::SeqCst) {
            return false;
        }
        self.client = Some(client);
        // Task and command ids belong to this brain session; the memory
        // context goes before any queued request, so its plan gets it.
        self.remembered_ids.clear();
        self.command_lines.clear();
        self.confirm_started.clear();
        self.results_seen = 0;
        self.send_memory();
        if self.live_wanted {
            // A reconnect (settings or scope change, Live from a stopped or
            // failed session) turns the microphone and live session back on.
            self.start_live_now();
        }
        true
    }

    /// The scope the settings pick: full screen on the chosen display, or
    /// Private bound to the chosen app instance (fails closed when gone).
    fn scope(&self) -> Result<CaptureScope, String> {
        let display = self.settings.display.max(1);
        let name = self.settings.private_app.trim();
        if name.is_empty() {
            return Ok(CaptureScope::FullScreen { display });
        }
        let binding = (self.pick)(name).ok_or_else(|| format!("no visible window of {name:?}; start it first"))?;
        Ok(CaptureScope::Private {
            display,
            binding,
            name: name.to_string(),
        })
    }

    fn ensure_brain(&mut self) -> bool {
        if self.task.owned() && self.task.child_alive() {
            self.status.brain = BrainState::Owned;
            return true;
        }
        if self.demo {
            // Demo always has its own child on a private loopback port: it
            // never borrows a brain someone else started.
            return self.spawn_brain(true);
        }
        if tray::listening(BRAIN_PORT) {
            self.task.state = BrainState::External;
            self.task.url = Some(brain_url(BRAIN_PORT));
            self.status.brain = BrainState::External;
            // Keys saved in the app are not pushed to a brain it did not
            // start: that one keeps its own environment.
            let saved = sharing::provider_named(&self.settings.provider)
                .and_then(|p| p.key_account)
                .is_some_and(|account| self.keys.iter().any(|(k, _)| k.as_str() == account));
            self.status.brain_note =
                sharing::external_brain_note(&brain_url(BRAIN_PORT), &self.settings.provider, saved);
            return true;
        }
        self.spawn_brain(false)
    }

    fn spawn_brain(&mut self, demo: bool) -> bool {
        self.status.phase = Phase::Starting;
        self.status.line = "Starting the brain".into();
        self.status.brain = BrainState::Starting;
        self.publish();
        let port = if demo {
            match tray::free_port() {
                Ok(p) => p,
                Err(e) => {
                    self.set_error("Cannot pick a port for Demo", e);
                    return false;
                }
            }
        } else {
            BRAIN_PORT
        };
        let fallback = std::env::var_os("FREEFALL_WINDOWS_PYTHON")
            .or_else(|| std::env::var_os("FREEFALL_PYTHON"))
            .map(PathBuf::from);
        let mut chosen = self.settings.clone();
        chosen.demo = demo;
        let keys: &[(String, String)] = if demo { &[] } else { &self.keys };
        let cmd = match tray::brain_command(&self.exe, port, fallback, self.log.clone(), &chosen, keys) {
            Ok(c) => c,
            Err(e) => {
                self.set_error("The bundled brain is missing", e);
                return false;
            }
        };
        self.status.brain_note = None;
        let mut child = match (self.launch)(&cmd) {
            Ok(c) => c,
            Err(e) => {
                self.set_error("Could not start the brain", e);
                return false;
            }
        };
        let stdin = child.stdin.take();
        self.task.child = Some(child);
        self.task.stdin = stdin;
        self.task.state = BrainState::Owned;
        self.task.url = Some(brain_url(port));
        self.status.brain = BrainState::Owned;
        let deadline = Instant::now() + Duration::from_secs(25);
        loop {
            if self.stop.load(Ordering::SeqCst) || self.quit.load(Ordering::SeqCst) {
                // Stopping a half-started brain is cleanup, not a task stop.
                self.task.stop_child();
                self.status.brain = self.task.state;
                return false;
            }
            if tray::listening(port) {
                return true;
            }
            if !self.task.child_alive() {
                self.set_error(
                    "The brain stopped before it was ready",
                    format!("see {}", self.log.display()),
                );
                return false;
            }
            if Instant::now() >= deadline {
                self.task.stop_child();
                self.set_error(
                    "The brain did not start in time",
                    format!("see {}", self.log.display()),
                );
                return false;
            }
            thread::sleep(Duration::from_millis(100));
        }
    }

    fn send_request(&mut self, request: String) {
        let replay = self.replay_next;
        self.replay_next = false;
        self.status.error = None;
        self.status.answer.clear();
        self.status.task = request.clone();
        self.status.last_request = Some(request.clone());
        self.status.phase = Phase::Running;
        self.status.line = "Thinking".into();
        self.status.brain = self.task.state;
        self.current = None;
        self.awaiting = true;
        self.publish();
        let Some(client) = self.client.as_mut() else {
            self.set_error("No brain session", "the session closed before the request was sent".into());
            return;
        };
        // A fresh frame before every request: the brain needs one to plan on,
        // and the first request after Continue has not sent one yet.
        match client.capture_once() {
            Ok(true) => {
                if let Some(why) = client.capture_stopped().map(str::to_string) {
                    self.set_error("Sharing stopped", why);
                    return;
                }
            }
            Ok(false) => {
                if let Some(why) = client.capture_stopped().map(str::to_string) {
                    self.set_error("Sharing stopped", why);
                    return;
                }
                self.set_error("No screen frame", "nothing was captured for this request".into());
                return;
            }
            Err(e) => {
                self.set_error("Screen capture failed", e);
                return;
            }
        }
        let sent = if replay {
            client.send_replay(&request)
        } else {
            client.send_text(&request)
        };
        if let Err(e) = sent {
            self.set_error("Could not send the request", e);
        }
    }

    fn step_connected(&mut self) {
        if self.status.phase != Phase::Running {
            // Idle: wait for the next command, but notice a closed brain or
            // one of our own children exiting.
            if self.task.owned() && !self.task.child_alive() {
                self.set_error(
                    "The brain stopped",
                    format!("see {}", self.log.display()),
                );
                return;
            }
            let Some(client) = self.client.as_mut() else {
                return;
            };
            match client.pump(Duration::from_millis(50)) {
                Ok(Some(event)) => self.event(event),
                Ok(None) => {}
                Err(e) => {
                    self.set_error("Brain connection lost", e);
                    return;
                }
            }
            self.refresh_answer();
            return;
        }
        if self.task.owned() && !self.task.child_alive() {
            self.set_error(
                "The brain stopped",
                format!("see {}", self.log.display()),
            );
            return;
        }
        let Some(client) = self.client.as_mut() else {
            return;
        };
        if let Err(e) = client.poll_user() {
            self.set_error("Could not read your input", e);
            return;
        }
        if client.stopped() {
            self.client = None;
            self.current = None;
            self.awaiting = false;
            self.status.phase = Phase::Stopped;
            self.status.line = "Stopped (Esc twice)".into();
            self.status.error = None;
            self.status.listening = false;
            self.status.voice_note = None;
            self.status.answer.clear();
            self.status.brain = self.task.state;
            return;
        }
        match client.pump(Duration::from_millis(50)) {
            Ok(Some(event)) => self.event(event),
            Ok(None) => {}
            Err(e) => {
                self.set_error("Brain connection lost", e);
                return;
            }
        }
        if self.status.phase == Phase::Running {
            self.refresh_answer();
        }
    }

    fn event(&mut self, event: BrainEvent) {
        match event {
            BrainEvent::SessionCreated(c) => {
                if self.status.phase == Phase::Starting {
                    self.status.line = format!("Connected to {}", c.brain);
                }
            }
            BrainEvent::Label(l) => {
                // Live's "Listening" label arrives while the session is idle
                // (no task running), so it is shown while Live is on too.
                if (self.status.phase == Phase::Running || self.status.live) && !l.label.is_empty() {
                    self.status.line = l.label;
                }
            }
            BrainEvent::Say(s) => {
                if !s.text.trim().is_empty() {
                    self.refresh_answer();
                }
            }
            BrainEvent::Error(e) => {
                if voice::classify_brain_error(&e.code, &e.message).is_some() {
                    // A voice problem (silence, a busy microphone, a busy
                    // task, a missing key or speech model): the session
                    // logged it and left a distinct plain line, which
                    // `sync_voice` shows. It is never a task or brain error.
                } else {
                    self.status.error = Some(e.message.clone());
                    self.status.line = format!("Error: {}", one_line(&e.message, 120));
                    self.status.voice_note = None;
                }
            }
            BrainEvent::TaskUpdated(t) => {
                let id = t.id_string();
                let now = history::now_ms();
                let session = self.brain_session();
                let mode = self.status.mode.as_str();
                self.book.update(&t, session.as_deref(), mode, now);
                // Only tasks the user started in the app go into memory,
                // once per brain session, and never Demo's scripted run.
                if history::remembers(&t, self.settings.memory, self.demo)
                    && self.remembered_ids.insert(id.clone())
                    && self.memory.record(&t.title, now)
                {
                    self.send_memory();
                }
                self.book.save(&self.history_path);
                self.lists_dirty = true;
                match t.state.as_str() {
                    "active" => {
                        self.current = Some(id);
                        self.awaiting = false;
                        self.status.phase = Phase::Running;
                        self.status.line = if t.title.is_empty() {
                            "Working".into()
                        } else {
                            one_line(&t.title, 120)
                        };
                        if !t.title.is_empty() {
                            self.status.task = t.title;
                        }
                        self.status.error = None;
                        self.status.voice_note = None;
                    }
                    "done" | "stopped" => {
                        let is_current = self.current.as_deref() == Some(id.as_str());
                        if !self.awaiting && self.current.is_none() {
                            // A repeated or old task update while idle.
                            return;
                        }
                        if self.awaiting || (self.current.is_some() && !is_current) {
                            // Old tasks are published before the new active
                            // task; do not mistake one for the new request.
                            return;
                        }
                        self.current = None;
                        self.awaiting = false;
                        self.status.voice_note = None;
                        self.refresh_answer();
                        if !t.title.is_empty() {
                            self.status.task = t.title;
                        }
                        if self.status.error.is_some() {
                            self.status.phase = Phase::Error;
                            if let Some(error) = self.status.error.clone() {
                                self.status.line = format!("Error: {}", one_line(&error, 120));
                            }
                        } else if t.state == "done" {
                            self.status.phase = Phase::Ready;
                            self.status.line = "Done".into();
                        } else {
                            self.status.phase = Phase::Stopped;
                            self.status.line = "Task stopped".into();
                        }
                        self.status.brain = self.task.state;
                    }
                    _ => {}
                }
            }
            BrainEvent::ClockReport(c) => {
                let session = self.brain_session();
                if self.book.clock(&c, session.as_deref()) {
                    self.book.save(&self.history_path);
                    self.lists_dirty = true;
                }
            }
            BrainEvent::Commands(c) => {
                for cmd in &c.cmds {
                    self.command_lines.insert(cmd.cmd_id.clone(), cmd.line.clone());
                }
            }
            BrainEvent::ConfirmRequest(r) => {
                // Only a confirmation that waits for Now or Cancel is shown
                // to the user: its wait is part of the step's Act clock.
                let waiting = self.client.as_ref().is_some_and(|c| c.pending_confirm().is_some());
                if waiting && let Some(id) = &r.cmd_id {
                    self.confirm_started.insert(id.clone(), history::now_ms());
                }
            }
            BrainEvent::AxQuery(_)
            | BrainEvent::LiveState(_)
            | BrainEvent::LiveTranscript(_)
            | BrainEvent::LiveActivity(_)
            | BrainEvent::Other(_) => {}
        }
    }

    fn refresh_answer(&mut self) {
        let Some(client) = self.client.as_ref() else {
            return;
        };
        if !client.said.is_empty() {
            let start = client.said.len().saturating_sub(3);
            self.status.answer = client.said[start..].join("\n");
        }
    }
}

fn brain_url(port: u16) -> String {
    format!("ws://127.0.0.1:{port}/v1/session")
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::tray::{DEMO_REQUEST, FIRST_RUN_TEXT};

    #[test]
    fn onboarding_cannot_ask_until_the_user_chooses() {
        let s = Status::initial(Settings::default());
        assert_eq!(s.phase, Phase::Onboarding);
        assert!(!s.can_ask() && !s.can_retry() && !s.can_stop());
        assert!(s.summary().contains("First launch"));
        assert!(FIRST_RUN_TEXT.contains("Try Demo"));
    }

    #[test]
    fn menu_controls_follow_the_phase() {
        let mut s = Status::initial(Settings {
            onboarded: true,
            demo: true,
            ..Settings::default()
        });
        assert_eq!(s.phase, Phase::Starting);
        assert!(s.can_stop() && !s.can_ask() && !s.can_retry());

        s.phase = Phase::Ready;
        s.last_request = Some(DEMO_REQUEST.into());
        assert!(s.can_ask() && s.can_retry() && !s.can_stop());

        s.phase = Phase::Running;
        assert!(!s.can_ask() && !s.can_retry() && s.can_stop());

        s.phase = Phase::Stopped;
        assert!(s.can_ask() && s.can_retry() && !s.can_stop());
        s.line = "Stopped".into();
        assert_eq!(s.menu_status(), "Status: Stopped");
        assert!(s.tray_tip().starts_with("Freefall — "));

        s.phase = Phase::Error;
        s.last_request = None;
        assert!(s.can_retry(), "Retry reconnects even before a request");
    }

    #[test]
    fn the_status_says_what_demo_shares_and_that_it_is_dry() {
        let mut s = Status::initial(Settings {
            onboarded: true,
            demo: true,
            ..Settings::default()
        });
        s.phase = Phase::Ready;
        s.brain = BrainState::Owned;
        s.last_request = Some(DEMO_REQUEST.into());
        s.answer = "This is a dry run. It posts nothing.".into();
        let text = s.summary();
        assert!(text.contains("Demo (no key, no network; dry run)"), "{text}");
        assert!(text.contains("Brain: started by Freefall"), "{text}");
        assert!(text.contains("Last request:"), "{text}");
        assert!(text.contains("This is a dry run"), "{text}");
    }

    #[test]
    fn summary_never_turns_a_request_into_a_second_line() {
        let mut s = Status::initial(Settings {
            onboarded: true,
            demo: true,
            ..Settings::default()
        });
        s.last_request = Some("first line\nsecond line".into());
        let text = s.summary();
        assert!(text.contains("Last request: first line second line"), "{text}");
        assert_eq!(text.lines().filter(|l| l.starts_with("Last request:")).count(), 1);
    }

    #[test]
    fn the_mode_line_names_the_input_mode_and_the_confirmation_waits() {
        let mut s = Status::initial(Settings {
            onboarded: true,
            mode: Mode::Background,
            ..Settings::default()
        });
        assert_eq!(s.mode_label(), "Background");
        assert!(s.summary().contains("Mode: Background\n"), "{}", s.summary());
        s.demo = true;
        assert_eq!(s.mode_label(), "Demo (no key, no network; dry run)");
        let mut s = Status::initial(Settings {
            onboarded: true,
            mode: Mode::Drive,
            drive_consent: true,
            ..Settings::default()
        });
        assert!(s.summary().contains("Mode: Drive (real pointer and keyboard)"), "{}", s.summary());
        s.confirm = Some(ConfirmPrompt {
            summary: "press return (send)".into(),
            remaining_s: 3,
        });
        assert!(
            s.summary().contains("Confirm: press return (send) (3 s left; Now or Cancel, else it is not done)"),
            "{}",
            s.summary()
        );
        assert!(s.menu_status().starts_with("Confirm: press return (send) (3 s · Now or Cancel)"), "{}", s.menu_status());
        assert!(s.tray_tip().contains("confirm: press return (send) (3 s)"), "{}", s.tray_tip());
        s.mode = Mode::Guide;
        s.demo = false;
        s.confirm = None;
        assert_eq!(s.mode_label(), "Guide (never acts)");
    }

    #[test]
    fn the_status_names_the_talk_key_and_a_voice_problem() {
        let mut s = Status::initial(Settings {
            onboarded: true,
            talk_key: Shortcut::parse("f8").unwrap(),
            ..Settings::default()
        });
        assert_eq!(s.talk_key, Shortcut::parse("f8").unwrap());
        assert!(!s.listening && s.voice_note.is_none());
        assert!(!s.summary().contains("Voice:"));
        // A voice problem while a task runs is shown beside the task, never
        // replacing its line or its phase.
        s.phase = Phase::Running;
        s.line = "Working".into();
        s.listening = true;
        s.voice_note = Some("A task is running. Press Stop first.".into());
        assert!(s.menu_status().contains("Voice: A task is running. Press Stop first."), "{}", s.menu_status());
        assert!(s.tray_tip().contains("A task is running. Press Stop first."), "{}", s.tray_tip());
        assert!(s.summary().contains("Status: Working\n"), "{}", s.summary());
        assert!(
            s.summary().contains("Voice: A task is running. Press Stop first.\n"),
            "{}",
            s.summary()
        );
        s.phase = Phase::Ready;
        s.line = "No speech heard. Hold to talk and speak clearly.".into();
        assert!(s.menu_status().contains("No speech heard. Hold to talk and speak clearly."));
        s.voice_note = None;
        assert!(!s.summary().contains("Voice:"));
    }

    #[test]
    fn an_external_brain_is_told_that_saved_keys_are_not_pushed_to_it() {
        let mut s = Status::initial(Settings::default());
        s.brain = BrainState::External;
        s.brain_note = sharing::external_brain_note("ws://127.0.0.1:8765", "OpenAI", true);
        let text = s.summary();
        assert!(text.contains("Note: Using the brain already running at ws://127.0.0.1:8765"), "{text}");
        assert!(text.contains("started outside the app"), "{text}");
        assert!(text.contains("Brain: already running (not managed by Freefall)"), "{text}");
        // A key saved for another provider is never named.
        s.brain_note = sharing::external_brain_note("ws://127.0.0.1:8765", "Demo", true);
        assert!(!s.summary().contains("Note:"));
    }

    #[test]
    fn the_status_shows_live_the_microphone_and_local_only_speech() {
        let mut s = Status::initial(Settings {
            onboarded: true,
            stt: "whisper-local".into(),
            ..Settings::default()
        });
        assert!(s.voice_stays_local);
        assert!(s.summary().contains("Microphone: off"), "{}", s.summary());
        assert!(s.summary().contains("Live: Voice stays on this PC: Live is off"), "{}", s.summary());
        s.live = true;
        s.live_detail = Some("gemini-4-live · 1 fps".into());
        let text = s.summary();
        assert!(text.contains("Live: gemini-4-live · 1 fps"), "{text}");
        assert!(text.contains("Microphone: on (Live)"), "{text}");
        assert!(s.menu_status().contains("Live: gemini-4-live · 1 fps"), "{}", s.menu_status());
        assert!(s.tray_tip().contains("Live: gemini-4-live · 1 fps"), "{}", s.tray_tip());
        s.live = false;
        s.live_detail = None;
        s.live_error = Some("no Gemini API key".into());
        assert!(s.summary().contains("Live: off (no Gemini API key)"), "{}", s.summary());
        assert!(s.menu_status().contains("Live off: no Gemini API key"), "{}", s.menu_status());
        s.live_error = None;
        s.live_note = Some("Accept the disclosure for Google first.".into());
        assert!(s.summary().contains("Live: off (Accept the disclosure for Google first.)"), "{}", s.summary());
        s.live_note = None;
        s.listening = true;
        assert!(s.summary().contains("Microphone: on (talk)"), "{}", s.summary());
        assert!(s.menu_status().contains("Status: Starting"), "{}", s.menu_status());
    }

    fn no_backends(_: bool, _: bool, _: bool) -> Result<Backends, String> {
        Err("no backends in this test".into())
    }
    fn no_launch(_: &tray::BrainCommand) -> Result<std::process::Child, String> {
        Err("no brain in this test".into())
    }
    fn no_pick(_: &str) -> Option<TargetBinding> {
        None
    }

    /// Sends one Live toggle to a worker whose brain must never start, and
    /// returns the first status that shows why Live was refused.
    fn live_refusal(settings: Settings) -> Status {
        let initial = Status::initial(settings.clone());
        let dir = std::env::temp_dir().join("freefall-live-refusal-tests");
        let mut worker = Worker::start(
            initial,
            settings,
            Vec::new(),
            dir.join("freefall-windows.exe"),
            dir.join("brain.log"),
            no_backends,
            no_launch,
            None,
            no_pick,
            None,
        );
        worker.live(true);
        let deadline = Instant::now() + Duration::from_secs(3);
        let mut refused = None;
        while Instant::now() < deadline {
            if let Ok(s) = worker.statuses().recv_timeout(Duration::from_millis(100))
                && s.live_note.is_some()
                && !s.live
            {
                refused = Some(s);
                break;
            }
        }
        worker.quit();
        refused.expect("no Live refusal status from the worker")
    }

    #[test]
    fn live_is_refused_while_local_speech_is_selected() {
        let s = live_refusal(Settings {
            onboarded: true,
            demo: true,
            stt: "whisper-local".into(),
            accepted: Some(Vec::new()),
            ..Settings::default()
        });
        assert_eq!(s.live_note.as_deref(), Some("Voice stays on this PC: Live is off"));
        assert!(!s.live && s.voice_stays_local);
        assert!(s.summary().contains("Live: off (Voice stays on this PC: Live is off)"), "{}", s.summary());
        assert!(s.summary().contains("Microphone: off"), "{}", s.summary());
        assert_eq!(s.phase, Phase::Starting, "a refusal is not a brain error");
    }

    #[test]
    fn live_refuses_a_company_the_disclosure_does_not_cover() {
        // Planner OpenRouter was accepted, the Live model's Google was not.
        let s = live_refusal(Settings {
            onboarded: true,
            provider: "OpenRouter".into(),
            decider: "local".into(),
            accepted: Some(vec!["OpenRouter".into()]),
            ..Settings::default()
        });
        assert_eq!(s.live_note.as_deref(), Some("Accept the disclosure for Google first."));
        assert!(!s.live);
        assert!(s.summary().contains("Live: off (Accept the disclosure for Google first.)"), "{}", s.summary());
        // With Google accepted (and Live off), the check passes: the worker
        // moves on to start a session (and the test's brain refuses to start).
        let settings = Settings {
            onboarded: true,
            provider: "OpenRouter".into(),
            decider: "local".into(),
            accepted: Some(vec!["OpenRouter".into(), "Google".into()]),
            ..Settings::default()
        };
        let initial = Status::initial(settings.clone());
        let dir = std::env::temp_dir().join("freefall-live-consent-ok-tests");
        let mut worker = Worker::start(
            initial,
            settings,
            Vec::new(),
            dir.join("freefall-windows.exe"),
            dir.join("brain.log"),
            no_backends,
            no_launch,
            None,
            no_pick,
            None,
        );
        worker.live(true);
        let deadline = Instant::now() + Duration::from_secs(3);
        let mut seen = false;
        while Instant::now() < deadline {
            if let Ok(s) = worker.statuses().recv_timeout(Duration::from_millis(100)) {
                if s.phase == Phase::Starting && s.live {
                    seen = true;
                    break;
                }
                if s.live_note.is_some() {
                    panic!("consent was covered, got refusal {:?}", s.live_note);
                }
            }
        }
        worker.quit();
        assert!(seen, "Live moved on to start its session once the company was accepted");
    }
}
