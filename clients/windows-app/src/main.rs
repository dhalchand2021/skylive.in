#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

//! Freefall for Windows: the desktop app.
//!
//! A tray app with a WebView2 popover (onboarding, settings, command box,
//! task steps, history), a floating confirmation card, a global push-to-talk
//! shortcut with microphone capture, agent voice playback, and the shared
//! Rust client core (`freefall-client-core`) with the real Windows backends
//! (capture, UI Automation, SendInput, low-level hooks) from
//! `freefall-windows`. The brain is the Python `serve` process this app
//! starts with a fresh owner token.

mod audio;
mod brain;
mod hotkey;
mod session;
mod settings;
mod tray;
mod tts;

use std::path::PathBuf;
use std::sync::mpsc::Sender;
use std::time::Duration;

use freefall_client_core::protocol::Mode;
use serde::Serialize;
use serde_json::{Value, json};
use tao::dpi::{LogicalSize, PhysicalPosition};
use tao::event::{Event, WindowEvent};
use tao::event_loop::{ControlFlow, EventLoopBuilder, EventLoopProxy};
use tao::platform::windows::WindowBuilderExtWindows;
use tao::window::{Icon, WindowBuilder};
use wry::{WebView, WebViewBuilder};

use audio::Mic;
use brain::BrainHandle;
use hotkey::{Hotkey, HotkeyEvent, HotkeyMonitor};
use session::{AppInfo, Configure, SessionEvent, UiCommand};
use settings::{KEY_ACCOUNTS, PROVIDERS, Settings, delete_key, set_launch_at_login, settings_for_ui, store_key};
use tray::{Tray, TrayEvent};

const MAIN_HTML: &str = include_str!("../ui/index.html");
const CONFIRM_HTML: &str = include_str!("../ui/confirm.html");
const OVERLAY_HTML: &str = include_str!("../ui/overlay.html");
const ICON_RGBA: &[u8] = include_bytes!("../assets/icon-48.rgba");
const ICON_PNG: &[u8] = include_bytes!("../assets/icon-64.png");

enum MainMsg {
    Session(SessionEvent),
    Tray(TrayEvent),
    Hotkey(HotkeyEvent),
    Brain(Result<BrainHandle, String>),
    Watch,
    Ipc(Value),
    IpcConfirm(Value),
    IpcOverlay(Value),
}

#[derive(Clone, Serialize)]
struct ConfirmUi {
    id: String,
    summary: String,
    countdown_s: f64,
}

#[derive(Clone, Serialize)]
struct TaskUi {
    id: String,
    title: String,
    state: String,
    notes: Vec<String>,
}

#[derive(Clone, Serialize)]
struct StepUi {
    cmd_id: String,
    line: String,
    ok: Option<bool>,
    error: Option<String>,
}

#[derive(Clone, Serialize)]
struct EntryUi {
    role: String,
    text: String,
}

#[derive(Clone, Serialize)]
struct TranscriptUi {
    role: String,
    text: String,
    is_final: bool,
}

struct UiState {
    settings: Settings,
    brain_state: String,
    brain_error: Option<String>,
    brain_notes: Vec<String>,
    session_phase: String,
    session_detail: String,
    verified: bool,
    disclosure: String,
    recipients: Vec<String>,
    consent: Option<Vec<String>>,
    confirm: Option<ConfirmUi>,
    live: bool,
    live_provider: Option<String>,
    live_error: Option<String>,
    transcripts: Vec<TranscriptUi>,
    ptt: bool,
    ptt_error: Option<String>,
    tasks: Vec<TaskUi>,
    current_task: Option<String>,
    steps: Vec<StepUi>,
    say: String,
    entries: Vec<EntryUi>,
    apps: Vec<AppInfo>,
    apps_loaded: bool,
    mic_available: bool,
    hotkey_label: String,
}

impl UiState {
    fn new(settings: Settings, mic_available: bool, hotkey_label: String) -> UiState {
        UiState {
            settings,
            brain_state: "starting".into(),
            brain_error: None,
            brain_notes: Vec::new(),
            session_phase: "waiting".into(),
            session_detail: "Starting the brain…".into(),
            verified: false,
            disclosure: String::new(),
            recipients: Vec::new(),
            consent: None,
            confirm: None,
            live: false,
            live_provider: None,
            live_error: None,
            transcripts: Vec::new(),
            ptt: false,
            ptt_error: None,
            tasks: Vec::new(),
            current_task: None,
            steps: Vec::new(),
            say: String::new(),
            entries: Vec::new(),
            apps: Vec::new(),
            apps_loaded: false,
            mic_available,
            hotkey_label,
        }
    }

    fn entry(&mut self, role: &str, text: impl Into<String>) {
        let text = text.into();
        if text.trim().is_empty() {
            return;
        }
        self.entries.push(EntryUi {
            role: role.into(),
            text,
        });
        if self.entries.len() > 120 {
            let drain = self.entries.len() - 120;
            self.entries.drain(..drain);
        }
    }

    fn snapshot(&self) -> Value {
        let providers: Vec<Value> = PROVIDERS
            .iter()
            .map(|p| {
                json!({
                    "id": p.id,
                    "name": p.name,
                    "vendor": p.vendor,
                    "default_model": p.default_model,
                    "key_env": p.key_env,
                    "key_hint": p.key_hint,
                    "scripted": p.scripted,
                    "key_saved": p.key_env.map(|e| settings::load_key(e).is_some()).unwrap_or(false),
                })
            })
            .collect();
        json!({
            "settings": settings_for_ui(&self.settings),
            "providers": providers,
            "brain": {
                "state": self.brain_state,
                "error": self.brain_error,
                "notes": self.brain_notes,
            },
            "session": {
                "phase": self.session_phase,
                "detail": self.session_detail,
                "verified": self.verified,
            },
            "disclosure": self.disclosure,
            "recipients": self.recipients,
            "consent": self.consent,
            "confirm": self.confirm,
            "live": {
                "on": self.live,
                "provider": self.live_provider,
                "error": self.live_error,
            },
            "transcripts": self.transcripts,
            "ptt": {"recording": self.ptt, "error": self.ptt_error},
            "tasks": self.tasks,
            "current_task": self.current_task,
            "steps": self.steps,
            "say": self.say,
            "entries": self.entries,
            "apps": self.apps,
            "apps_loaded": self.apps_loaded,
            "mic_available": self.mic_available,
            "hotkey": self.hotkey_label,
            "icon": icon_data_url(),
        })
    }
}

fn icon_data_url() -> String {
    static URL: std::sync::OnceLock<String> = std::sync::OnceLock::new();
    URL.get_or_init(|| {
        const TABLE: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
        let mut out = String::from("data:image/png;base64,");
        let mut i = 0;
        while i + 2 < ICON_PNG.len() {
            let n = ((ICON_PNG[i] as u32) << 16) | ((ICON_PNG[i + 1] as u32) << 8) | ICON_PNG[i + 2] as u32;
            out.push(TABLE[(n >> 18) as usize & 63] as char);
            out.push(TABLE[(n >> 12) as usize & 63] as char);
            out.push(TABLE[(n >> 6) as usize & 63] as char);
            out.push(TABLE[n as usize & 63] as char);
            i += 3;
        }
        let left = ICON_PNG.len() - i;
        if left == 1 {
            let n = (ICON_PNG[i] as u32) << 16;
            out.push(TABLE[(n >> 18) as usize & 63] as char);
            out.push(TABLE[(n >> 12) as usize & 63] as char);
            out.push('=');
            out.push('=');
        } else if left == 2 {
            let n = ((ICON_PNG[i] as u32) << 16) | ((ICON_PNG[i + 1] as u32) << 8);
            out.push(TABLE[(n >> 18) as usize & 63] as char);
            out.push(TABLE[(n >> 12) as usize & 63] as char);
            out.push(TABLE[(n >> 6) as usize & 63] as char);
            out.push('=');
        }
        out
    })
    .clone()
}

fn push_main(webview: &WebView, state: &UiState, last: &mut String, ready: bool) {
    if !ready {
        return;
    }
    let json = state.snapshot().to_string();
    if *last == json {
        return;
    }
    *last = json.clone();
    let script = format!("window.__ff && window.__ff.state({json});");
    let _ = webview.evaluate_script(&script);
}

fn push_confirm(webview: &WebView, confirm: Option<&ConfirmUi>, ready: bool) {
    if !ready {
        return;
    }
    let payload = match confirm {
        Some(c) => json!({"show": true, "id": c.id, "summary": c.summary, "countdown_s": c.countdown_s}),
        None => json!({"show": false}),
    };
    let script = format!("window.__ffConfirm && window.__ffConfirm({});", payload);
    let _ = webview.evaluate_script(&script);
}

fn effective_mode(settings: &Settings) -> Mode {
    let requested = Mode::parse(&settings.mode).unwrap_or(Mode::DryRun);
    if settings.provider_def().scripted {
        return if requested == Mode::Guide {
            Mode::Guide
        } else {
            Mode::DryRun
        };
    }
    if requested == Mode::Drive && !settings.drive_consent {
        return if settings.private_app.trim().is_empty() {
            Mode::DryRun
        } else {
            Mode::Background
        };
    }
    if requested == Mode::Background && settings.private_app.trim().is_empty() {
        return Mode::DryRun;
    }
    requested
}

fn configure_for(settings: &Settings, brain: &BrainHandle) -> Configure {
    Configure {
        brain_url: brain.url.clone(),
        owner_token: brain.owner_token.clone(),
        mode: effective_mode(settings),
        private_app: settings.private_app.clone(),
        drive_consent: settings.drive_consent,
    }
}

fn start_brain_async(settings: Settings, proxy: EventLoopProxy<MainMsg>) {
    std::thread::Builder::new()
        .name("freefall-brain-start".into())
        .spawn(move || {
            let exe = std::env::current_exe().unwrap_or_else(|_| PathBuf::from("freefall.exe"));
            let result = BrainHandle::start(&settings, &exe);
            let _ = proxy.send_event(MainMsg::Brain(result));
        })
        .ok();
}

fn icon_path() -> Option<PathBuf> {
    let mut candidates = Vec::new();
    if let Ok(exe) = std::env::current_exe()
        && let Some(dir) = exe.parent()
    {
        candidates.push(dir.join("freefall.ico"));
        candidates.push(dir.join("assets").join("freefall.ico"));
    }
    candidates.push(
        PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("assets")
            .join("freefall.ico"),
    );
    candidates.into_iter().find(|p| p.is_file())
}

fn round_corners(title: &str) {
    use windows::Win32::Graphics::Dwm::{
        DWM_WINDOW_CORNER_PREFERENCE, DWMWA_WINDOW_CORNER_PREFERENCE, DwmSetWindowAttribute,
    };
    fn wide(s: &str) -> Vec<u16> {
        s.encode_utf16().chain(std::iter::once(0)).collect()
    }
    let w = wide(title);
    // SAFETY: find the top-level window by its unique title and set the DWM
    // corner preference (Windows 11; fails harmlessly on older builds).
    unsafe {
        if let Ok(hwnd) = windows::Win32::UI::WindowsAndMessaging::FindWindowW(
            windows::core::PCWSTR::null(),
            windows::core::PCWSTR(w.as_ptr()),
        ) && !hwnd.0.is_null()
        {
            let pref = DWM_WINDOW_CORNER_PREFERENCE(2); // DWMWCP_ROUND
            let _ = DwmSetWindowAttribute(
                hwnd,
                DWMWA_WINDOW_CORNER_PREFERENCE,
                &pref as *const _ as *const std::ffi::c_void,
                std::mem::size_of::<DWM_WINDOW_CORNER_PREFERENCE>() as u32,
            );
        }
    }
}

fn exclude_from_capture(title: &str) {
    use windows::Win32::UI::WindowsAndMessaging::{FindWindowW, SetWindowDisplayAffinity, WDA_EXCLUDEFROMCAPTURE};
    fn wide(s: &str) -> Vec<u16> {
        s.encode_utf16().chain(std::iter::once(0)).collect()
    }
    let w = wide(title);
    // SAFETY: find the unique overlay window and keep it out of captures.
    unsafe {
        if let Ok(hwnd) = FindWindowW(windows::core::PCWSTR::null(), windows::core::PCWSTR(w.as_ptr()))
            && !hwnd.0.is_null()
        {
            let _ = SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE);
        }
    }
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let start_minimized = args.iter().any(|a| a == "--minimized" || a == "--hidden");

    // Single instance: a second launch shows the running window and exits.
    let _instance = match tray::lock_single_instance() {
        Some(lock) => lock,
        None => {
            if !tray::signal_existing() {
                tray::message_box(
                    "Freefall",
                    "Freefall is already running. Look for the leaf icon in the system tray.",
                );
            }
            return;
        }
    };

    // Per-monitor DPI awareness (physical pixels everywhere). COM on this
    // (UI) thread is left to tao, which initializes it as STA for drag and
    // drop; the session worker initializes COM as MTA on its own thread.
    // SAFETY: process-wide DPI setting before any window is created.
    unsafe {
        let _ = windows::Win32::UI::HiDpi::SetProcessDpiAwarenessContext(
            windows::Win32::UI::HiDpi::DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2,
        );
    }

    let settings = Settings::load();
    let hotkey_label = Hotkey::parse(&settings.hotkey)
        .map(|h| h.label())
        .unwrap_or_else(|_| settings.hotkey.clone());

    let event_loop = EventLoopBuilder::<MainMsg>::with_user_event().build();
    let proxy = event_loop.create_proxy();

    // Tray icon and its menu.
    let mut tray_icon: Option<Tray> = tray::Tray::start(icon_path().as_deref(), {
        let p = proxy.clone();
        move |ev| {
            let _ = p.send_event(MainMsg::Tray(ev));
        }
    })
    .ok();

    // Global push-to-talk shortcut.
    let mut hotkey_monitor = start_hotkey(&settings.hotkey, proxy.clone());

    // Session worker.
    let (session_tx, _session_join) = session::spawn(Box::new({
        let p = proxy.clone();
        move |ev| {
            let _ = p.send_event(MainMsg::Session(ev));
        }
    }));

    // Microphone (built paused; PTT and Live play/pause it).
    let mic: Option<Mic> = {
        let tx = session_tx.clone();
        match Mic::new(move |chunk| {
            let _ = tx.send(UiCommand::AudioChunk(chunk));
        }) {
            Ok(m) => Some(m),
            Err(e) => {
                eprintln!("microphone: {e}");
                None
            }
        }
    };
    let mic_available = mic.is_some();

    // Brain (started in the background so the window appears at once).
    start_brain_async(settings.clone(), proxy.clone());

    // Watchdog: brain notes/exits every half second.
    {
        let p = proxy.clone();
        std::thread::Builder::new()
            .name("freefall-watch".into())
            .spawn(move || {
                loop {
                    std::thread::sleep(Duration::from_millis(500));
                    if p.send_event(MainMsg::Watch).is_err() {
                        break;
                    }
                }
            })
            .ok();
    }

    let window_icon = Icon::from_rgba(ICON_RGBA.to_vec(), 48, 48).ok();

    // Main popover window (frameless dark card like the Mac app).
    let main_window = WindowBuilder::new()
        .with_title("Freefall")
        .with_inner_size(LogicalSize::new(860.0, 660.0))
        .with_min_inner_size(LogicalSize::new(760.0, 560.0))
        .with_resizable(true)
        .with_decorations(false)
        .with_visible(!start_minimized)
        .with_always_on_top(settings.always_on_top)
        .with_window_icon(window_icon.clone())
        .build(&event_loop)
        .expect("main window");
    round_corners("Freefall");

    let main_webview = WebViewBuilder::new()
        .with_html(MAIN_HTML)
        .with_devtools(cfg!(debug_assertions))
        .with_ipc_handler({
            let p = proxy.clone();
            move |req| {
                if let Ok(v) = serde_json::from_str::<Value>(req.body()) {
                    let _ = p.send_event(MainMsg::Ipc(v));
                }
            }
        })
        .build(&main_window)
        .expect("main webview");

    // Floating confirmation card (shown only while a confirmation waits).
    let confirm_window = WindowBuilder::new()
        .with_title("Freefall Confirmation")
        .with_inner_size(LogicalSize::new(480.0, 176.0))
        .with_resizable(false)
        .with_decorations(false)
        .with_visible(false)
        .with_always_on_top(true)
        .with_window_icon(window_icon)
        .build(&event_loop)
        .expect("confirm window");
    round_corners("Freefall Confirmation");
    let confirm_webview = WebViewBuilder::new()
        .with_html(CONFIRM_HTML)
        .with_ipc_handler({
            let p = proxy.clone();
            move |req| {
                if let Ok(v) = serde_json::from_str::<Value>(req.body()) {
                    let _ = p.send_event(MainMsg::IpcConfirm(v));
                }
            }
        })
        .build(&confirm_window)
        .expect("confirm webview");

    // Transparent, click-through overlay covering the primary monitor: the
    // companion pointer and the brain's drawings. Excluded from screen
    // captures and never focusable.
    let (ov_x, ov_y, ov_w, ov_h) = main_window
        .primary_monitor()
        .map(|m| {
            (
                m.position().x,
                m.position().y,
                m.size().width.max(1) as i32,
                m.size().height.max(1) as i32,
            )
        })
        .unwrap_or((0, 0, 1920, 1080));
    let overlay_window = WindowBuilder::new()
        .with_title("Freefall Overlay")
        .with_inner_size(tao::dpi::PhysicalSize::new(ov_w as u32, ov_h as u32))
        .with_position(PhysicalPosition::new(ov_x, ov_y))
        .with_resizable(false)
        .with_decorations(false)
        .with_transparent(true)
        .with_visible(false)
        .with_always_on_top(true)
        .with_focusable(false)
        .with_skip_taskbar(true)
        .build(&event_loop)
        .expect("overlay window");
    let _ = overlay_window.set_ignore_cursor_events(true);
    if std::env::var_os("FREEFALL_OVERLAY_CAPTURABLE").is_none() {
        exclude_from_capture("Freefall Overlay");
    }
    let overlay_webview = WebViewBuilder::new()
        .with_html(OVERLAY_HTML)
        .with_transparent(true)
        .with_ipc_handler({
            let p = proxy.clone();
            move |req| {
                if let Ok(v) = serde_json::from_str::<Value>(req.body()) {
                    let _ = p.send_event(MainMsg::IpcOverlay(v));
                }
            }
        })
        .build(&overlay_window)
        .expect("overlay webview");

    let mut state = UiState::new(settings.clone(), mic_available, hotkey_label);
    let mut brain: Option<BrainHandle> = None;
    let mut ui_ready = false;
    let mut confirm_ready = false;
    let mut last_json = String::new();
    let mut ptt_active = false;
    let mut live_on = false;
    let mut speaker: Option<tts::Speaker> = None;
    let mut overlay_ready = false;
    let mut overlay_queue: Vec<Value> = Vec::new();
    let mut overlay_visible = false;

    event_loop.run(move |event, _target, control_flow| {
        *control_flow = ControlFlow::Wait;
        match event {
            Event::WindowEvent { window_id, event, .. }
                if window_id == main_window.id() && matches!(event, WindowEvent::CloseRequested) =>
            {
                // Closing the window keeps Freefall in the tray.
                main_window.set_visible(false);
            }
            Event::UserEvent(msg) => {
                match msg {
                    MainMsg::Brain(Ok(handle)) => {
                        let notes = handle.notes.clone();
                        brain = Some(handle);
                        state.brain_state = "ready".into();
                        state.brain_error = None;
                        state.brain_notes = notes;
                        if let Some(b) = &brain {
                            let cfg = configure_for(&state.settings, b);
                            let _ = session_tx.send(UiCommand::Configure(cfg));
                        }
                    }
                    MainMsg::Brain(Err(e)) => {
                        brain = None;
                        state.brain_state = "error".into();
                        state.brain_error = Some(e);
                        state.session_detail = "Brain not available".into();
                    }
                    MainMsg::Watch => {
                        if let Some(b) = brain.as_mut() {
                            let notes = b.refresh_notes();
                            if notes != state.brain_notes {
                                state.brain_notes = notes;
                            }
                            if let Some(why) = b.exited() {
                                brain = None;
                                state.brain_state = "error".into();
                                state.brain_error = Some(why);
                                state.session_detail = "The brain stopped".into();
                            }
                        }
                    }
                    MainMsg::Session(ev) => match ev {
                        SessionEvent::Status {
                            phase,
                            detail,
                            verified,
                        } => {
                            state.session_phase = phase;
                            state.session_detail = detail;
                            state.verified = verified;
                        }
                        SessionEvent::Disclosure { line, recipients } => {
                            state.disclosure = line;
                            state.recipients = recipients;
                        }
                        SessionEvent::ConsentNeeded { recipients } => {
                            state.consent = Some(recipients);
                            main_window.set_visible(true);
                            main_window.set_focus();
                        }
                        SessionEvent::Task {
                            id,
                            state: tstate,
                            title,
                            notes,
                        } => {
                            if let Some(t) = state.tasks.iter_mut().find(|t| t.id == id) {
                                t.title = title;
                                t.state = tstate.clone();
                                t.notes = notes;
                            } else {
                                state.tasks.push(TaskUi {
                                    id: id.clone(),
                                    title,
                                    state: tstate.clone(),
                                    notes,
                                });
                                if state.tasks.len() > 30 {
                                    let drain = state.tasks.len() - 30;
                                    state.tasks.drain(..drain);
                                }
                            }
                            if tstate == "active" || tstate == "queued" {
                                state.current_task = Some(id);
                            }
                        }
                        SessionEvent::Label { label, detail } => {
                            if let Some(d) = detail {
                                state.session_detail = d;
                            } else if matches!(label.as_str(), "Paused" | "Listening" | "Waiting") {
                                state.session_detail = label;
                            }
                        }
                        SessionEvent::Commands { cmds } => {
                            for (cmd_id, line) in cmds {
                                state.steps.push(StepUi {
                                    cmd_id,
                                    line,
                                    ok: None,
                                    error: None,
                                });
                            }
                        }
                        SessionEvent::Result {
                            cmd_id,
                            line,
                            ok,
                            error,
                        } => {
                            if let Some(step) = state.steps.iter_mut().rev().find(|s| s.cmd_id == cmd_id) {
                                step.ok = Some(ok);
                                step.error = error;
                                if step.line.is_empty()
                                    && let Some(l) = line
                                {
                                    step.line = l;
                                }
                            } else {
                                state.steps.push(StepUi {
                                    cmd_id,
                                    line: line.unwrap_or_default(),
                                    ok: Some(ok),
                                    error,
                                });
                            }
                        }
                        SessionEvent::Say(text) => {
                            state.say = text.clone();
                            state.entry("say", text.clone());
                            if state.settings.voice_replies && !state.live {
                                if speaker.is_none() {
                                    match tts::Speaker::new() {
                                        Ok(sp) => speaker = Some(sp),
                                        Err(e) => state.entry("log", format!("voice replies: {e}")),
                                    }
                                }
                                if let Some(sp) = &speaker {
                                    sp.speak(&text);
                                }
                            }
                        }
                        SessionEvent::Error { code, message } => {
                            state.entry("error", format!("{message} ({code})"));
                        }
                        SessionEvent::Confirm {
                            confirm_id,
                            summary,
                            countdown_s,
                        } => {
                            state.confirm = Some(ConfirmUi {
                                id: confirm_id,
                                summary,
                                countdown_s,
                            });
                            if let Some(mon) = main_window.primary_monitor() {
                                let size = mon.size();
                                let pos = mon.position();
                                let w = 480;
                                let x = pos.x + ((size.width as i32 - w) / 2).max(0);
                                let y = pos.y + 72;
                                confirm_window.set_outer_position(PhysicalPosition::new(x, y));
                            }
                            confirm_window.set_visible(true);
                            confirm_window.set_focus();
                            push_confirm(&confirm_webview, state.confirm.as_ref(), confirm_ready);
                        }
                        SessionEvent::ConfirmDone {
                            confirm_id,
                            approved,
                            timed_out,
                        } => {
                            if state.confirm.as_ref().is_some_and(|c| c.id == confirm_id) {
                                state.confirm = None;
                                confirm_window.set_visible(false);
                                push_confirm(&confirm_webview, None, confirm_ready);
                                if timed_out {
                                    state.entry("system", "Confirmation timed out: denied.");
                                } else if approved {
                                    state.entry("system", "Approved.");
                                } else {
                                    state.entry("system", "Declined.");
                                }
                            }
                        }
                        SessionEvent::Live { on, provider, error } => {
                            state.live = on;
                            state.live_provider = provider;
                            state.live_error = error.clone();
                            if let Some(e) = error {
                                state.entry("error", e);
                            }
                            if !on && live_on {
                                if let Some(m) = &mic {
                                    m.stop();
                                }
                            }
                            live_on = on;
                        }
                        SessionEvent::Transcript { role, text, is_final } => {
                            state.transcripts.push(TranscriptUi { role, text, is_final });
                            if state.transcripts.len() > 40 {
                                let drain = state.transcripts.len() - 40;
                                state.transcripts.drain(..drain);
                            }
                        }
                        SessionEvent::Apps(apps) => {
                            state.apps = apps;
                            state.apps_loaded = true;
                        }
                        SessionEvent::Stopped { by_user } => {
                            if overlay_ready {
                                let _ =
                                    overlay_webview.evaluate_script("window.__overlay && window.__overlay.clear();");
                            }
                            if let Some(sp) = &speaker {
                                sp.stop();
                            }
                            if by_user {
                                state.entry("system", "Stopped.");
                            }
                            state.ptt = false;
                            state.live = false;
                            ptt_active = false;
                            live_on = false;
                            if let Some(m) = &mic {
                                m.stop();
                            }
                        }
                        SessionEvent::Ptt { recording, error } => {
                            state.ptt = recording;
                            state.ptt_error = error.clone();
                            if let Some(e) = error {
                                state.entry("error", format!("Microphone: {e}"));
                                ptt_active = false;
                                if let Some(m) = &mic {
                                    m.stop();
                                }
                            }
                        }
                        SessionEvent::Draw(mut value) => {
                            let clear = value.get("shape").and_then(Value::as_str) == Some("clear");
                            if !clear && let Some(obj) = value.as_object_mut() {
                                obj.insert("origin".into(), json!([ov_x, ov_y]));
                            }
                            if overlay_ready {
                                if !clear && !overlay_visible {
                                    overlay_window.set_visible(true);
                                    overlay_visible = true;
                                }
                                let script = if clear {
                                    "window.__overlay && window.__overlay.clear();".to_string()
                                } else {
                                    format!("window.__overlay && window.__overlay.add({value});")
                                };
                                let _ = overlay_webview.evaluate_script(&script);
                            } else if !clear {
                                overlay_queue.push(value);
                            }
                        }
                        SessionEvent::Log(line) => {
                            state.entry("log", line);
                        }
                    },
                    MainMsg::Tray(ev) => match ev {
                        TrayEvent::Show => {
                            main_window.set_visible(true);
                            main_window.set_minimized(false);
                            main_window.set_focus();
                        }
                        TrayEvent::Stop => {
                            stop_now(
                                &session_tx,
                                &mic,
                                &mut ptt_active,
                                &mut live_on,
                                &state,
                                &main_webview,
                                &mut last_json,
                                ui_ready,
                            );
                        }
                        TrayEvent::Quit => {
                            quit_now(&session_tx, &mic, &mut brain, &mut tray_icon, &mut hotkey_monitor);
                        }
                    },
                    MainMsg::Hotkey(ev) => match ev {
                        HotkeyEvent::PttDown => {
                            if !ptt_active {
                                if let Some(m) = &mic {
                                    m.start();
                                    ptt_active = true;
                                    state.ptt = true;
                                    state.ptt_error = None;
                                    let _ = session_tx.send(UiCommand::PttStart);
                                } else {
                                    state.entry("error", "No microphone found: connect one and restart Freefall.");
                                }
                            }
                        }
                        HotkeyEvent::PttUp => {
                            if ptt_active {
                                ptt_active = false;
                                state.ptt = false;
                                if let Some(m) = &mic {
                                    m.stop();
                                }
                                let _ = session_tx.send(UiCommand::AudioEnd);
                            }
                        }
                    },
                    MainMsg::IpcConfirm(v) => match v.get("cmd").and_then(Value::as_str) {
                        Some("confirm_ready") => {
                            confirm_ready = true;
                            push_confirm(&confirm_webview, state.confirm.as_ref(), confirm_ready);
                        }
                        Some("confirm_answer") => {
                            let id = v.get("id").and_then(Value::as_str).unwrap_or("").to_string();
                            let approved = v.get("approved").and_then(Value::as_bool).unwrap_or(false);
                            if state.confirm.as_ref().is_some_and(|c| c.id == id) {
                                let _ = session_tx.send(UiCommand::Confirm {
                                    confirm_id: id,
                                    approved,
                                });
                            }
                        }
                        _ => {}
                    },
                    MainMsg::IpcOverlay(v) => match v.get("cmd").and_then(Value::as_str) {
                        Some("ready") => {
                            overlay_ready = true;
                            if !overlay_queue.is_empty() {
                                overlay_window.set_visible(true);
                                overlay_visible = true;
                                for item in overlay_queue.drain(..) {
                                    let script = format!("window.__overlay && window.__overlay.add({item});");
                                    let _ = overlay_webview.evaluate_script(&script);
                                }
                            }
                        }
                        Some("empty") => {
                            overlay_window.set_visible(false);
                            overlay_visible = false;
                        }
                        _ => {}
                    },
                    MainMsg::Ipc(v) => match v.get("cmd").and_then(Value::as_str).unwrap_or("") {
                        "ready" => {
                            ui_ready = true;
                        }
                        "jserror" => {
                            state.entry(
                                "error",
                                format!(
                                    "UI script error: {}",
                                    v.get("message").and_then(Value::as_str).unwrap_or("")
                                ),
                            );
                        }
                        "submit" => {
                            let text = v.get("text").and_then(Value::as_str).unwrap_or("").trim().to_string();
                            if let Some(sp) = &speaker {
                                sp.stop();
                            }
                            if !text.is_empty() {
                                state.entry("user", text.clone());
                                state.steps.clear();
                                state.say.clear();
                                state.current_task = None;
                                let _ = session_tx.send(UiCommand::Submit(text));
                            }
                        }
                        "stop" => {
                            stop_now(
                                &session_tx,
                                &mic,
                                &mut ptt_active,
                                &mut live_on,
                                &state,
                                &main_webview,
                                &mut last_json,
                                ui_ready,
                            );
                        }
                        "set_mode" => {
                            let mode = v.get("mode").and_then(Value::as_str).unwrap_or("dry-run");
                            if let Some(m) = Mode::parse(mode) {
                                if m == Mode::Drive && !state.settings.drive_consent {
                                    state.entry(
                                        "system",
                                        "Drive mode needs your consent: enable it in the confirmation dialog first.",
                                    );
                                } else if m == Mode::Background && state.settings.private_app.trim().is_empty() {
                                    state.entry("system", "Background mode needs a target app: pick one first.");
                                } else {
                                    state.settings.mode = m.as_str().into();
                                }
                                let _ = state.settings.save();
                                send_configure(&session_tx, &state.settings, brain.as_ref());
                            }
                        }
                        "set_private" => {
                            let app = v.get("app").and_then(Value::as_str).unwrap_or("").trim().to_string();
                            state.settings.private_app = app.clone();
                            if app.is_empty() && state.settings.mode == "background" {
                                state.settings.mode = "dry-run".into();
                            }
                            let _ = state.settings.save();
                            send_configure(&session_tx, &state.settings, brain.as_ref());
                            state.entry(
                                "system",
                                if app.is_empty() {
                                    "Sharing: full screen".into()
                                } else {
                                    format!("Sharing only the windows of {app}")
                                },
                            );
                        }
                        "list_apps" => {
                            state.apps_loaded = false;
                            let _ = session_tx.send(UiCommand::ListApps);
                        }
                        "set_drive_consent" => {
                            let on = v.get("value").and_then(Value::as_bool).unwrap_or(false);
                            state.settings.drive_consent = on;
                            if !on && state.settings.mode == "drive" {
                                state.settings.mode = "dry-run".into();
                            }
                            let _ = state.settings.save();
                            send_configure(&session_tx, &state.settings, brain.as_ref());
                        }
                        "live" => {
                            let on = v.get("on").and_then(Value::as_bool).unwrap_or(false);
                            if on {
                                if let Some(sp) = &speaker {
                                    sp.stop();
                                }
                                if let Some(m) = &mic {
                                    m.start();
                                    live_on = true;
                                    let speak = state.settings.live_speak;
                                    let _ = session_tx.send(UiCommand::Live {
                                        on: true,
                                        provider: None,
                                        speak,
                                    });
                                } else {
                                    state.entry("error", "No microphone found: connect one and restart Freefall.");
                                }
                            } else {
                                live_on = false;
                                if let Some(m) = &mic {
                                    m.stop();
                                }
                                let _ = session_tx.send(UiCommand::Live {
                                    on: false,
                                    provider: None,
                                    speak: false,
                                });
                            }
                        }
                        "ptt_start" => {
                            if !ptt_active {
                                if let Some(m) = &mic {
                                    m.start();
                                    ptt_active = true;
                                    state.ptt = true;
                                    state.ptt_error = None;
                                    let _ = session_tx.send(UiCommand::PttStart);
                                } else {
                                    state.entry("error", "No microphone found: connect one and restart Freefall.");
                                }
                            }
                        }
                        "ptt_stop" => {
                            if ptt_active {
                                ptt_active = false;
                                state.ptt = false;
                                if let Some(m) = &mic {
                                    m.stop();
                                }
                                let _ = session_tx.send(UiCommand::AudioEnd);
                            }
                        }
                        "confirm_answer" => {
                            let id = v.get("id").and_then(Value::as_str).unwrap_or("").to_string();
                            let approved = v.get("approved").and_then(Value::as_bool).unwrap_or(false);
                            if state.confirm.as_ref().is_some_and(|c| c.id == id) {
                                let _ = session_tx.send(UiCommand::Confirm {
                                    confirm_id: id,
                                    approved,
                                });
                            }
                        }
                        "consent_accept" => {
                            let recipients = state.consent.take().unwrap_or_default();
                            let _ = session_tx.send(UiCommand::ConsentAccept { recipients });
                        }
                        "consent_decline" => {
                            state.consent = None;
                            let _ = session_tx.send(UiCommand::ConsentDecline);
                        }
                        "settings" | "save_settings" => match apply_settings(&mut state.settings, &v) {
                            Ok(brain_changed) => {
                                if let Err(e) = set_launch_at_login(state.settings.launch_at_login) {
                                    state.entry("error", e);
                                }
                                main_window.set_always_on_top(state.settings.always_on_top);
                                let _ = state.settings.save();
                                if let Ok(hk) = Hotkey::parse(&state.settings.hotkey) {
                                    state.hotkey_label = hk.label();
                                    hotkey_monitor.take();
                                    hotkey_monitor = start_hotkey(&state.settings.hotkey, proxy.clone());
                                }
                                if brain_changed {
                                    brain.take();
                                    state.brain_state = "starting".into();
                                    state.brain_error = None;
                                    state.brain_notes.clear();
                                    state.session_detail = "Starting the brain…".into();
                                    start_brain_async(state.settings.clone(), proxy.clone());
                                } else {
                                    send_configure(&session_tx, &state.settings, brain.as_ref());
                                }
                                state.entry("system", "Settings saved.");
                            }
                            Err(e) => state.entry("error", e),
                        },
                        "clear_key" => {
                            let env = v.get("env").and_then(Value::as_str).unwrap_or("");
                            if KEY_ACCOUNTS.contains(&env) {
                                let _ = delete_key(env);
                                state.entry("system", format!("Removed the saved {env}."));
                                brain.take();
                                state.brain_state = "starting".into();
                                state.brain_error = None;
                                state.session_detail = "Starting the brain…".into();
                                start_brain_async(state.settings.clone(), proxy.clone());
                            }
                        }
                        "drag" => {
                            let _ = main_window.drag_window();
                        }
                        "minimize" => {
                            main_window.set_minimized(true);
                        }
                        "hide" => {
                            main_window.set_visible(false);
                        }
                        "quit" => {
                            if let Some(sp) = &speaker {
                                sp.stop();
                            }
                            quit_now(&session_tx, &mic, &mut brain, &mut tray_icon, &mut hotkey_monitor);
                        }
                        _ => {}
                    },
                }
                push_main(&main_webview, &state, &mut last_json, ui_ready);
            }
            _ => {}
        }
    });
}

fn send_configure(tx: &Sender<UiCommand>, settings: &Settings, brain: Option<&BrainHandle>) {
    if let Some(b) = brain {
        let cfg = configure_for(settings, b);
        let _ = tx.send(UiCommand::Configure(cfg));
    }
}

fn start_hotkey(spec: &str, proxy: EventLoopProxy<MainMsg>) -> Option<HotkeyMonitor> {
    let hotkey = Hotkey::parse(spec).ok()?;
    match HotkeyMonitor::start(hotkey, move |ev| {
        let _ = proxy.send_event(MainMsg::Hotkey(ev));
    }) {
        Ok(m) => Some(m),
        Err(e) => {
            eprintln!("hotkey: {e}");
            None
        }
    }
}

#[allow(clippy::too_many_arguments)]
fn stop_now(
    session_tx: &Sender<UiCommand>,
    mic: &Option<Mic>,
    ptt_active: &mut bool,
    live_on: &mut bool,
    state: &UiState,
    webview: &WebView,
    last_json: &mut String,
    ready: bool,
) {
    *ptt_active = false;
    *live_on = false;
    if let Some(m) = mic {
        m.stop();
    }
    let _ = session_tx.send(UiCommand::Stop);
    push_main(webview, state, last_json, ready);
}

fn quit_now(
    session_tx: &Sender<UiCommand>,
    mic: &Option<Mic>,
    brain: &mut Option<BrainHandle>,
    tray_icon: &mut Option<Tray>,
    hotkey_monitor: &mut Option<HotkeyMonitor>,
) -> ! {
    if let Some(m) = mic {
        m.stop();
    }
    let _ = session_tx.send(UiCommand::Shutdown);
    // Dropping these stops the brain child, removes the tray icon and unhooks
    // the shortcut; the session worker releases any held keys on shutdown.
    brain.take();
    tray_icon.take();
    hotkey_monitor.take();
    std::thread::sleep(Duration::from_millis(120));
    std::process::exit(0);
}

/// Apply the settings dialog's fields. Returns whether the brain needs a
/// restart (provider, model, voice settings or a newly stored key changed).
fn apply_settings(settings: &mut Settings, v: &Value) -> Result<bool, String> {
    let before = (
        settings.provider.clone(),
        settings.model.clone(),
        settings.stt.clone(),
        settings.stt_language.clone(),
    );
    let mut key_changed = false;

    if let Some(provider) = v.get("provider").and_then(Value::as_str) {
        let Some(def) = PROVIDERS.iter().find(|p| p.id == provider) else {
            return Err(format!("unknown provider {provider:?}"));
        };
        if settings.provider != def.id {
            settings.provider = def.id.to_string();
            if v.get("model").and_then(Value::as_str).is_none() {
                settings.model = def.default_model.to_string();
            }
        }
    }
    if let Some(model) = v.get("model").and_then(Value::as_str) {
        let m = model.trim();
        settings.model = if m.is_empty() {
            settings.provider_def().default_model.to_string()
        } else {
            m.to_string()
        };
    }
    if let Some(stt) = v.get("stt").and_then(Value::as_str) {
        settings.stt = match stt.trim() {
            "" | "off" => "off".into(),
            "openai" => "openai:gpt-4o-mini-transcribe".into(),
            "deepgram" => "deepgram:nova-3".into(),
            "fake" => "fake:hello from the microphone".into(),
            other => other.to_string(),
        };
    }
    if let Some(lang) = v.get("stt_language").and_then(Value::as_str) {
        settings.stt_language = lang.trim().to_ascii_lowercase();
    }
    if let Some(key) = v.get("api_key").and_then(Value::as_str) {
        let key = key.trim();
        if !key.is_empty()
            && let Some(env) = settings.provider_def().key_env
        {
            store_key(env, key)?;
            key_changed = true;
        }
    }
    if let Some(key) = v.get("openai_key").and_then(Value::as_str) {
        let key = key.trim();
        if !key.is_empty() {
            store_key("OPENAI_API_KEY", key)?;
            key_changed = true;
        }
    }
    if let Some(key) = v.get("deepgram_key").and_then(Value::as_str) {
        let key = key.trim();
        if !key.is_empty() {
            store_key("DEEPGRAM_API_KEY", key)?;
            key_changed = true;
        }
    }
    if let Some(b) = v.get("always_on_top").and_then(Value::as_bool) {
        settings.always_on_top = b;
    }
    if let Some(b) = v.get("launch_at_login").and_then(Value::as_bool) {
        settings.launch_at_login = b;
    }
    if let Some(b) = v.get("draw").and_then(Value::as_bool) {
        settings.draw = b;
    }
    if let Some(b) = v.get("voice_replies").and_then(Value::as_bool) {
        settings.voice_replies = b;
    }
    if let Some(b) = v.get("live_speak").and_then(Value::as_bool) {
        settings.live_speak = b;
    }
    if let Some(b) = v.get("drive_consent").and_then(Value::as_bool) {
        settings.drive_consent = b;
        if !b && settings.mode == "drive" {
            settings.mode = "dry-run".into();
        }
    }
    if let Some(hk) = v.get("hotkey").and_then(Value::as_str) {
        let spec = hk.trim().to_ascii_lowercase();
        Hotkey::parse(&spec)?;
        settings.hotkey = spec;
    }
    if settings.provider_def().scripted && !matches!(settings.mode.as_str(), "dry-run" | "guide") {
        settings.mode = "dry-run".into();
    }
    if v.get("finish_onboarding").and_then(Value::as_bool) == Some(true) {
        settings.onboarded = true;
    }
    if v.get("reset_onboarding").and_then(Value::as_bool) == Some(true) {
        settings.onboarded = false;
    }
    let after = (
        settings.provider.clone(),
        settings.model.clone(),
        settings.stt.clone(),
        settings.stt_language.clone(),
    );
    Ok(key_changed || before != after)
}
