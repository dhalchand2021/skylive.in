//! Interactive Windows app features wired to the OS-neutral UI & core:
//! Voice (hold-to-talk mic, Live mode, SAPI5 + OpenAI TTS, speech models),
//! Confirmations, Answer Insert, Drawings overlay, Memory, Per-app Notes,
//! Custom Shortcuts, Updates, and the 7-tab Settings actions.

use std::io::{BufRead, BufReader};
use std::os::windows::process::CommandExt;
use std::process::{Command, Stdio};
use std::sync::Arc;
use std::sync::atomic::Ordering;
use std::sync::mpsc::channel;
use std::time::Duration;

use freefall_client_core::privacy::TargetBinding;
use freefall_client_core::protocol::{DrawEvent, Mode, Point};
use freefall_client_core::transport::WsTransport;
use windows::Win32::Foundation::{HWND, LPARAM, POINT, WPARAM};
use windows::Win32::UI::Input::KeyboardAndMouse::{
    GetAsyncKeyState, HOT_KEY_MODIFIERS, MOD_ALT, MOD_CONTROL, MOD_NOREPEAT, MOD_SHIFT, MOD_WIN, RegisterHotKey,
    UnregisterHotKey, VK_CONTROL, VK_ESCAPE, VK_LWIN, VK_MENU, VK_RWIN, VK_SHIFT,
};
use windows::Win32::UI::WindowsAndMessaging::{
    GetCursorPos, GetForegroundWindow, PostMessageW, SetWindowDisplayAffinity, WDA_EXCLUDEFROMCAPTURE, WDA_NONE,
};

use super::{App, HOTKEY_OPEN_ID, HOTKEY_STOP_ID, HOTKEY_TALK_ID, LAST_FOREGROUND, PageKind, WM_APP_EVENT, unix_now};
use crate::ui::app_notes;
use crate::ui::brain::{self, LOCAL_SPEECH_MODELS};
use crate::ui::draw::{FieldId, Hit};
use crate::ui::model::SessionEvent;
use crate::ui::speech_models::CLOUD_VOICES;
use crate::ui::store::{CaptureMode, CursorSpeed, PointerTolerance, ShortcutSpec, VoiceEngine, VoiceSttProvider};
use crate::ui::worker::{self, WorkerCmd};
use crate::win::gui::audio::{self, MicCapture};
use crate::win::gui::speech::{self, SpeakConfig};
use crate::win::gui::{keys, system};

const CREATE_NO_WINDOW: u32 = 0x0800_0000;
const CREATE_NEW_CONSOLE: u32 = 0x0000_0010;

/// Messages delivered from background helper threads to the UI thread.
pub(super) enum BgMsg {
    SpeechStatus {
        epoch: u64,
        line: String,
    },
    SpeechInstallLine {
        job_id: u64,
        line: String,
    },
    SpeechInstallEnded {
        job_id: u64,
    },
    SpeechImportPicked {
        idx: usize,
        path: Option<std::path::PathBuf>,
    },
    SpeechRemoved {
        id: String,
        error: Option<String>,
        restart_brain: bool,
    },
    QwenSetupEnded {
        ok: bool,
        error: Option<String>,
    },
    AppNotes(Result<app_notes::Answer, String>),
    UpdateChecked {
        manual: bool,
        version: Option<String>,
        url: Option<String>,
        note: String,
    },
}

impl App {
    // ---- Shortcuts ----

    pub(super) fn unregister_shortcuts(&mut self) {
        // SAFETY: unregister our own hotkey IDs.
        unsafe {
            for id in [HOTKEY_OPEN_ID, HOTKEY_TALK_ID, HOTKEY_STOP_ID] {
                let _ = UnregisterHotKey(Some(self.popover), id);
            }
        }
    }

    pub(super) fn register_shortcuts(&mut self) {
        self.unregister_shortcuts();
        let ime = system::has_east_asian_ime();
        let mut note: Option<String> = None;

        // 1. Push-to-talk (hold) shortcut
        let mut talk = self.settings.talk_shortcut.unwrap_or(if ime {
            ShortcutSpec::FALLBACK_TALK
        } else {
            ShortcutSpec::DEFAULT_TALK
        });
        if register_spec(self.popover, HOTKEY_TALK_ID, talk).is_err() {
            if talk == ShortcutSpec::DEFAULT_TALK
                && register_spec(self.popover, HOTKEY_TALK_ID, ShortcutSpec::FALLBACK_TALK).is_ok()
            {
                talk = ShortcutSpec::FALLBACK_TALK;
                note = Some(if ime {
                    "Ctrl+Space switches your input method, so Freefall talks with Ctrl+Shift+Space on this PC.".into()
                } else {
                    "Another app holds Ctrl+Space, so Freefall talks with Ctrl+Shift+Space on this PC.".into()
                });
            } else {
                note = Some(format!(
                    "Another app holds {}. Change it in Settings > Shortcuts.",
                    talk.display()
                ));
            }
        }
        self.talk_hotkey_display = talk.display();
        self.talk_vk = talk.vk;
        self.model.talk_hotkey = self.talk_hotkey_display.clone();

        // 2. Open command box shortcut (always registered so keyboard opening works out of the box)
        let default_open = if talk == ShortcutSpec::DEFAULT_OPEN {
            ShortcutSpec::FALLBACK_TALK
        } else {
            ShortcutSpec::DEFAULT_OPEN
        };
        let open = self.settings.open_shortcut.unwrap_or(default_open);
        if open != talk {
            if register_spec(self.popover, HOTKEY_OPEN_ID, open).is_ok() {
                self.model.hotkey = open.display();
            } else {
                self.model.hotkey = open.display();
                if note.is_none() {
                    note = Some(format!(
                        "Another app holds {}. Change it in Settings > Shortcuts.",
                        open.display()
                    ));
                }
            }
        } else {
            self.model.hotkey = talk.display();
        }

        // 3. Optional extra Stop shortcut
        if let Some(stop_sc) = self.settings.stop_shortcut {
            let _ = register_spec(self.popover, HOTKEY_STOP_ID, stop_sc);
        }

        self.hotkey_note = note;
    }

    pub(super) fn record_shortcut_key(&mut self, i: usize, vk: u16) -> bool {
        let Some(slot) = self.pages[i].settings.recording_shortcut else {
            return false;
        };
        if vk == VK_ESCAPE.0 {
            self.pages[i].settings.recording_shortcut = None;
            self.layout_page(i);
            return true;
        }
        // Ignore bare modifier presses until a non-modifier key arrives.
        if matches!(vk, 0x10 | 0x11 | 0x12 | 0x5B | 0x5C | 0xA0..=0xA5) {
            return true;
        }
        // SAFETY: plain read of current modifier state.
        let down = |k: u16| unsafe { GetAsyncKeyState(k as i32) < 0 };
        let spec = ShortcutSpec {
            vk,
            ctrl: down(VK_CONTROL.0),
            alt: down(VK_MENU.0),
            shift: down(VK_SHIFT.0),
            win: down(VK_LWIN.0) || down(VK_RWIN.0),
        };
        if !spec.ctrl && !spec.alt && !spec.shift && !spec.win {
            self.hotkey_note = Some("Include Ctrl, Alt, Shift or Win in a shortcut.".into());
            self.layout_page(i);
            return true;
        }
        match slot {
            0 => self.settings.talk_shortcut = Some(spec),
            1 => self.settings.open_shortcut = Some(spec),
            2 => self.settings.stop_shortcut = Some(spec),
            _ => {}
        }
        self.pages[i].settings.recording_shortcut = None;
        self.store.save_settings(&self.settings);
        self.register_shortcuts();
        self.relayout_pages();
        self.relayout();
        true
    }

    // ---- Persistent interactive session ----

    pub(super) fn send_worker(&self, cmd: WorkerCmd) -> bool {
        self.worker_tx.as_ref().is_some_and(|tx| tx.send(cmd).is_ok())
    }

    pub(super) fn ensure_session(&mut self, forced_mode: Option<Mode>) {
        let mode = brain::effective_mode(
            forced_mode.unwrap_or(self.model.mode),
            &self.settings.provider,
            self.settings.drive_consent,
        );
        if self.worker_tx.is_some() && self.worker_alive.load(Ordering::Acquire) && self.worker_mode == Some(mode) {
            return;
        }
        self.reset_session();
        self.stop = Arc::new(std::sync::atomic::AtomicBool::new(false));
        let stop = self.stop.clone();
        let alive = Arc::new(std::sync::atomic::AtomicBool::new(true));
        self.worker_alive = alive.clone();
        let draw_paused = self.draw_paused.clone();
        let tx = self.sender.clone();
        let hwnd = self.popover.0 as isize;
        let (cmd_tx, cmd_rx) = channel::<WorkerCmd>();
        self.worker_tx = Some(cmd_tx);
        self.worker_mode = Some(mode);
        let wait = self.brain_to_wait_for();
        // Private mode fails closed: keep Some("") when no app is chosen so
        // prepare_full refuses instead of falling back to full-screen capture.
        let private_app =
            (self.settings.capture_mode == CaptureMode::App).then(|| self.settings.private_app.trim().to_string());
        let target_hwnd = if mode == Mode::Background || self.settings.capture_mode == CaptureMode::App {
            LAST_FOREGROUND.get()
        } else {
            0
        };
        // The brain this app started (its address and owner token), or one the
        // user runs with auto-start off; never another program on its port.
        let connection = self.brain_connection(false);
        let drive_consent = self.settings.drive_consent;
        let interrupt_on_input = self.settings.interrupt_on_input;
        let confirmations = Some(self.settings.confirm_risky);
        let drawing_on = self.settings.drawing_on;
        let drawings_visible = self.settings.drawings_visible && self.settings.capture_mode != CaptureMode::App;
        let pointer_rule = self.settings.pointer_tolerance.to_rule();
        let smooth_pointer_flag = self.smooth_pointer_flag.clone();
        let cursor_speed_bits = self.cursor_speed_bits.clone();
        let initial_memory = self
            .settings
            .memory_enabled
            .then(|| self.memory.context())
            .filter(|s| !s.is_empty());
        let player = self.voice_player.clone();

        std::thread::Builder::new()
            .name("freefall-session".into())
            .spawn(move || {
                struct AliveGuard(Arc<std::sync::atomic::AtomicBool>);
                impl Drop for AliveGuard {
                    fn drop(&mut self) {
                        self.0.store(false, Ordering::Release);
                    }
                }
                let _alive_guard = AliveGuard(alive);
                let pointer_tx = tx.clone();
                let pointer_push: worker::PointerPush = Arc::new(move |e: SessionEvent| {
                    let _ = pointer_tx.send(e);
                    // SAFETY: wakes UI thread on our own window so the Drop begins
                    // flying before a Drive-mode smooth glide finishes.
                    unsafe {
                        let _ = PostMessageW(Some(HWND(hwnd as *mut _)), WM_APP_EVENT, WPARAM(0), LPARAM(0));
                    }
                });
                let mut emit = |e: SessionEvent| {
                    let _ = tx.send(e);
                    unsafe {
                        let _ = PostMessageW(Some(HWND(hwnd as *mut _)), WM_APP_EVENT, WPARAM(0), LPARAM(0));
                    }
                };
                let (brain_url, owner_token) = match connection {
                    Ok(c) => c,
                    Err(note) => {
                        emit(SessionEvent::Unreachable { note });
                        return;
                    }
                };
                if let Some((host, port)) = wait {
                    let until = std::time::Instant::now() + App::BRAIN_WAIT;
                    while std::time::Instant::now() < until && !super::listening(&host, port) {
                        std::thread::sleep(Duration::from_millis(400));
                    }
                }
                match super::prepare_full(
                    mode,
                    target_hwnd,
                    private_app.as_deref(),
                    drive_consent,
                    interrupt_on_input,
                    confirmations,
                    drawing_on,
                    drawings_visible,
                    pointer_rule,
                    smooth_pointer_flag,
                    cursor_speed_bits,
                    stop,
                ) {
                    Ok((mut cfg, backends, monitor)) => {
                        cfg.owner_token = owner_token;
                        let voice_cb = Box::new(move |_ts: f64, _seq: u32, pcm: &[u8]| {
                            player.play(pcm.to_vec());
                        });
                        let state_probe: worker::StateProbe = Box::new(|| {
                            let mut pt = POINT::default();
                            // SAFETY: plain cursor and foreground queries.
                            let fg = unsafe {
                                let _ = GetCursorPos(&mut pt);
                                GetForegroundWindow()
                            };
                            let front = (!fg.is_invalid()).then(|| {
                                let (pid, _) = crate::win::probe::owner_of(fg);
                                crate::win::probe::start_time(pid).map(|start_time| TargetBinding { pid, start_time })
                            });
                            (
                                Point {
                                    x: pt.x as f64,
                                    y: pt.y as f64,
                                },
                                front.flatten(),
                            )
                        });
                        worker::run_persistent(
                            cfg,
                            || WsTransport::connect(&brain_url, Duration::from_secs(5)),
                            backends,
                            monitor,
                            initial_memory.as_deref(),
                            cmd_rx,
                            Some(voice_cb),
                            Some(state_probe),
                            draw_paused,
                            Some(pointer_push),
                            &mut emit,
                        );
                    }
                    Err(e) => {
                        emit(SessionEvent::Unreachable { note: e });
                    }
                }
            })
            .ok();
    }

    pub(super) fn reset_session(&mut self) {
        self.stop_speech();
        self.worker_alive.store(false, Ordering::Release);
        self.worker_mode = None;
        if let Some(tx) = self.worker_tx.take() {
            let _ = tx.send(WorkerCmd::Shutdown);
        }
    }

    // ---- Confirmations ----

    pub(super) fn reply_confirm(&mut self, approved: bool) {
        let Some(c) = self.model.confirm.take() else { return };
        let _ = self.send_worker(WorkerCmd::ConfirmReply { id: c.id, approved });
        if approved {
            self.model
                .set_buddy(crate::ui::theme::BuddyState::Working, "Working", self.now());
        } else {
            self.model
                .set_buddy(crate::ui::theme::BuddyState::Paused, "Cancelled", self.now());
        }
        self.relayout();
    }

    // ---- Answer Insert ----

    pub(super) fn insert_answer(&mut self) {
        let Some(text) = self.model.answer.clone() else { return };
        if self.model.answer_is_problem || text.trim().is_empty() {
            return;
        }
        self.hide_popover();
        self.ensure_session(None);
        if self.send_worker(WorkerCmd::AnswerInsert { text }) {
            self.model.answer_note = Some("Inserting\u{2026}".into());
        } else {
            self.model.answer_note = Some("Not connected".into());
        }
        self.relayout();
    }

    // ---- Voice (Mic, Live, TTS, Speech Models) ----

    pub(super) fn play_test_reply(&mut self, custom: Option<&str>) {
        let raw = custom.unwrap_or("Hi, this is Freefall. Answers appear on screen, and I can read them out loud too.");
        let text = crate::ui::i18n::tr(raw);
        let cfg = self.speak_config();
        self.speaker.stop();
        self.speaker.speak(&text, &cfg);
    }

    pub(super) fn speak_if_enabled(&mut self, text: &str) {
        if !self.settings.voice_on || self.model.live {
            return;
        }
        let cfg = self.speak_config();
        self.speaker.speak(text, &cfg);
    }

    pub(super) fn stop_speech(&mut self) {
        self.speaker.stop();
    }

    fn speak_config(&self) -> SpeakConfig {
        SpeakConfig {
            engine: self.settings.voice_engine,
            voice: self.settings.voice_name.clone(),
            rate: self.settings.voice_rate,
            openai_key: keys::read("OPENAI_API_KEY"),
        }
    }

    pub(super) fn start_listening(&mut self, hold_key: bool) {
        if self.model.listening || self.model.live {
            return;
        }
        if !self.model.consent {
            self.model.notice = Some("Read what is sent and to whom, then press I understand.".into());
            self.show_popover();
            self.relayout();
            return;
        }
        self.stop_speech();
        self.ensure_session(None);
        let Some(tx) = self.worker_tx.clone() else { return };
        let level_ref = self.mic_level_bits.clone();
        let pref = self.settings.microphone.as_deref().unwrap_or("");
        match MicCapture::start(
            pref,
            Box::new(move |pcm, lv| {
                level_ref.store(lv.to_bits(), Ordering::Relaxed);
                let _ = tx.send(WorkerCmd::AudioChunk(pcm));
            }),
        ) {
            Ok(cap) => {
                self.mic = Some(cap);
                self.talk_held = hold_key;
                self.model.listening = true;
                self.model
                    .set_buddy(crate::ui::theme::BuddyState::Listening, "Listening", self.now());
                self.relayout();
            }
            Err(e) => {
                self.talk_held = false;
                self.model.notice = Some(e);
                self.relayout();
            }
        }
    }

    pub(super) fn stop_listening(&mut self) {
        if !self.model.listening {
            return;
        }
        self.talk_held = false;
        self.model.listening = false;
        self.model.mic_level = 0.0;
        self.mic_level_bits.store(0, Ordering::Relaxed);
        if !self.model.live {
            self.mic = None;
            let _ = self.send_worker(WorkerCmd::AudioEnd);
            self.model
                .set_buddy(crate::ui::theme::BuddyState::Thinking, "Thinking", self.now());
        }
        self.relayout();
    }

    pub(super) fn set_live(&mut self, on: bool) {
        if on == self.model.live {
            return;
        }
        if on {
            if self.settings.voice_stays_local() {
                self.model.notice = Some("Live mode is unavailable while Voice stays on this PC is turned on.".into());
                self.relayout();
                return;
            }
            if !self.model.consent {
                self.model.notice = Some("Read what is sent and to whom, then press I understand.".into());
                self.relayout();
                return;
            }
            self.wants_live = true;
            self.stop_speech();
            self.ensure_session(None);
            let Some(tx) = self.worker_tx.clone() else { return };
            let level_ref = self.mic_level_bits.clone();
            let pref = self.settings.microphone.as_deref().unwrap_or("");
            match MicCapture::start(
                pref,
                Box::new(move |pcm, lv| {
                    level_ref.store(lv.to_bits(), Ordering::Relaxed);
                    let _ = tx.send(WorkerCmd::AudioChunk(pcm));
                }),
            ) {
                Ok(cap) => {
                    self.mic = Some(cap);
                    let provider =
                        (!self.settings.live_provider.trim().is_empty()).then(|| self.settings.live_provider.clone());
                    let _ = self.send_worker(WorkerCmd::LiveStart {
                        provider,
                        speak: Some(self.settings.voice_on),
                    });
                    self.model.live = true;
                    self.model.live_detail = Some("Starting Live\u{2026}".into());
                }
                Err(e) => {
                    self.wants_live = false;
                    self.model.notice = Some(e);
                }
            }
        } else {
            self.wants_live = false;
            self.model.live = false;
            self.model.live_detail = None;
            if !self.model.listening {
                self.mic = None;
                self.mic_level_bits.store(0, Ordering::Relaxed);
            }
            let _ = self.send_worker(WorkerCmd::LiveStop);
            self.voice_player.flush();
            if !self.model.busy() {
                self.model.set_buddy(crate::ui::theme::BuddyState::Idle, "", self.now());
            }
        }
        self.refresh_disclosure();
        self.relayout();
    }

    pub(super) fn tick_voice(&mut self) {
        let bits = self.mic_level_bits.load(Ordering::Relaxed);
        self.model.mic_level = f32::from_bits(bits);
        // Release hold-to-talk when the user lets go of the talk key.
        if self.talk_held && self.talk_vk != 0 {
            // SAFETY: plain read of key state.
            let still_down = unsafe { GetAsyncKeyState(self.talk_vk as i32) < 0 };
            if !still_down {
                self.stop_listening();
            }
        }
    }

    // ---- Drawings & Capture Affinity ----

    pub(super) fn set_drawing_paused(&mut self, paused: bool) {
        self.draw_paused.store(paused, Ordering::Relaxed);
        let ev = self.draw_board.set_paused(paused);
        let _ = self.send_worker(WorkerCmd::DrawEvent(ev));
    }

    pub(super) fn clear_drawings_by_user(&mut self) {
        if let Some(ev) = self.draw_board.clear_by_user() {
            let _ = self.send_worker(WorkerCmd::DrawEvent(ev));
        }
    }

    pub(super) fn send_draw_event(&self, ev: DrawEvent) {
        let _ = self.send_worker(WorkerCmd::DrawEvent(ev));
    }

    pub(super) fn sync_draw_overlay_capture(&mut self) {
        let visible = self.settings.drawings_visible && self.settings.capture_mode != CaptureMode::App;
        if let Some(ov) = self.draw_overlay.as_mut() {
            ov.set_visible_to_capture(visible);
        }
    }

    pub(super) fn sync_capture_affinity(&self) {
        let aff = if self.settings.let_model_see_freefall && self.settings.capture_mode != CaptureMode::App {
            WDA_NONE
        } else {
            WDA_EXCLUDEFROMCAPTURE
        };
        // SAFETY: setting display affinity on our own windows.
        unsafe {
            let _ = SetWindowDisplayAffinity(self.popover, aff);
            let _ = SetWindowDisplayAffinity(self.companion.hwnd, aff);
            for pg in &self.pages {
                let _ = SetWindowDisplayAffinity(pg.hwnd, aff);
            }
        }
    }

    // ---- Memory ----

    pub(super) fn record_memory_if_needed(&mut self, text: &str, user_origin: bool) {
        if !self.settings.memory_enabled || !user_origin {
            return;
        }
        self.memory.record(text, unix_now());
        self.sync_memory_to_worker();
    }

    pub(super) fn sync_memory_to_worker(&self) {
        let ctx = if self.settings.memory_enabled {
            self.memory.context()
        } else {
            String::new()
        };
        let _ = self.send_worker(WorkerCmd::MemorySet(ctx));
    }

    // ---- Speech Models, App Notes & Updates (brain CLI off UI thread) ----

    fn brain_python(&self) -> Option<(std::path::PathBuf, Vec<&'static str>)> {
        let (py, flags, _) = std::env::current_exe().ok().and_then(|e| system::brain_command(&e))?;
        Some((py, flags))
    }

    pub(super) fn refresh_speech_models(&mut self) {
        self.speech_install.begin_refresh();
        self.speech_status_gen = self.speech_status_gen.wrapping_add(1);
        let epoch = self.speech_status_gen;
        let Some((py, flags)) = self.brain_python() else {
            self.speech_install.mark_no_brain();
            return;
        };
        let tx = self.bg_tx.clone();
        let hwnd = self.popover.0 as isize;
        std::thread::spawn(move || {
            let out = Command::new(&py)
                .args(&flags)
                .args(["-m", "freefall.cli", "speech-model", "status", "--all-runtimes"])
                .creation_flags(CREATE_NO_WINDOW)
                .output();
            if let Ok(o) = out {
                for line in String::from_utf8_lossy(&o.stdout).lines() {
                    let _ = tx.send(BgMsg::SpeechStatus {
                        epoch,
                        line: line.to_string(),
                    });
                }
                unsafe {
                    let _ = PostMessageW(Some(HWND(hwnd as *mut _)), WM_APP_EVENT, WPARAM(0), LPARAM(0));
                }
            }
        });
    }

    pub(super) fn install_speech_model(&mut self, idx: usize) {
        let Some(sm) = LOCAL_SPEECH_MODELS.get(idx) else { return };
        if !self.speech_install.begin(sm.id) {
            return;
        }
        let id = sm.id.to_string();
        self.spawn_speech_worker(vec![
            "-m".into(),
            "freefall.cli".into(),
            "speech-model".into(),
            "install".into(),
            id,
        ]);
    }

    pub(super) fn pick_speech_model_import(&mut self, page_idx: usize, idx: usize) {
        let Some(sm) = LOCAL_SPEECH_MODELS.get(idx) else { return };
        if self.speech_picking || !self.speech_install.can_install(sm.id) {
            return;
        }
        self.speech_picking = true;
        let owner_raw = self.pages.get(page_idx).map(|p| p.hwnd).unwrap_or(self.popover).0 as isize;
        let popover_raw = self.popover.0 as isize;
        let title = crate::ui::i18n::tr("Choose speech model folder").into_owned();
        let tx = self.bg_tx.clone();
        std::thread::spawn(move || {
            let path = system::pick_folder(HWND(owner_raw as *mut _), &title);
            let _ = tx.send(BgMsg::SpeechImportPicked { idx, path });
            // SAFETY: wakes UI thread on our own window.
            unsafe {
                let _ = PostMessageW(Some(HWND(popover_raw as *mut _)), WM_APP_EVENT, WPARAM(0), LPARAM(0));
            }
        });
    }

    fn start_speech_import(&mut self, idx: usize, source: std::path::PathBuf) {
        let Some(sm) = LOCAL_SPEECH_MODELS.get(idx) else { return };
        if !self.speech_install.begin_import(sm.id) {
            return;
        }
        let id = sm.id.to_string();
        self.spawn_speech_worker(vec![
            "-m".into(),
            "freefall.cli".into(),
            "speech-model".into(),
            "import".into(),
            id,
            "--from".into(),
            source.to_string_lossy().into_owned(),
        ]);
    }

    fn spawn_speech_worker(&mut self, args: Vec<String>) {
        let Some((py, flags)) = self.brain_python() else {
            self.speech_install.cancel();
            return;
        };
        self.speech_job_id = self.speech_job_id.wrapping_add(1);
        let job_id = self.speech_job_id;
        let tx = self.bg_tx.clone();
        let hwnd = self.popover.0 as isize;
        let child = Command::new(&py)
            .args(&flags)
            .args(&args)
            .creation_flags(CREATE_NO_WINDOW)
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn();
        match child {
            Ok(mut ch) => {
                let stdout = ch.stdout.take();
                self.speech_child = Some(ch);
                std::thread::spawn(move || {
                    if let Some(out) = stdout {
                        let mut reader = BufReader::new(out);
                        let mut buf = Vec::new();
                        loop {
                            buf.clear();
                            match reader.read_until(b'\n', &mut buf) {
                                Ok(0) | Err(_) => break,
                                Ok(_) => {
                                    let line = String::from_utf8_lossy(&buf).trim_end_matches(['\r', '\n']).to_string();
                                    let _ = tx.send(BgMsg::SpeechInstallLine { job_id, line });
                                    // SAFETY: wakes UI thread on our own window.
                                    unsafe {
                                        let _ = PostMessageW(
                                            Some(HWND(hwnd as *mut _)),
                                            WM_APP_EVENT,
                                            WPARAM(0),
                                            LPARAM(0),
                                        );
                                    }
                                }
                            }
                        }
                    }
                    let _ = tx.send(BgMsg::SpeechInstallEnded { job_id });
                    // SAFETY: wakes UI thread on our own window.
                    unsafe {
                        let _ = PostMessageW(Some(HWND(hwnd as *mut _)), WM_APP_EVENT, WPARAM(0), LPARAM(0));
                    }
                });
            }
            Err(_) => {
                self.speech_install.cancel();
            }
        }
    }

    pub(super) fn cancel_speech_download(&mut self) {
        self.speech_job_id = self.speech_job_id.wrapping_add(1);
        if let Some(mut ch) = self.speech_child.take() {
            let _ = ch.kill();
            let _ = ch.wait();
        }
        self.speech_install.cancel();
        self.refresh_speech_models();
    }

    pub(super) fn remove_speech_model(&mut self, idx: usize) {
        let Some(sm) = LOCAL_SPEECH_MODELS.get(idx) else { return };
        if sm.is_built_in() || self.speech_install.working.is_some() {
            return;
        }
        let Some((py, flags)) = self.brain_python() else { return };
        let id = sm.id.to_string();
        // If the brain we started currently uses this model, switch away and stop it
        // BEFORE deleting files so Windows releases open ONNX / worker file handles.
        let mut restart_brain = false;
        if self.settings.speech_model == id {
            let fallback = self
                .speech_install
                .installed()
                .into_iter()
                .find(|other| *other != id.as_str())
                .unwrap_or_default()
                .to_string();
            self.settings.speech_model = fallback;
            self.store.save_settings(&self.settings);
            self.refresh_disclosure();
            if self.brain.is_some() {
                self.reset_session();
                self.stop_brain();
                restart_brain = true;
            }
        }
        let tx = self.bg_tx.clone();
        let hwnd = self.popover.0 as isize;
        std::thread::spawn(move || {
            let res = Command::new(&py)
                .args(&flags)
                .args(["-m", "freefall.cli", "speech-model", "remove", &id])
                .creation_flags(CREATE_NO_WINDOW)
                .output();
            let error = match res {
                Ok(o) if o.status.success() => None,
                Ok(o) => {
                    let stdout = String::from_utf8_lossy(&o.stdout);
                    let msg = stdout
                        .lines()
                        .find_map(|l| l.trim().strip_prefix("error "))
                        .map(str::trim)
                        .filter(|s| !s.is_empty())
                        .unwrap_or("Could not remove the speech model.")
                        .to_string();
                    Some(msg)
                }
                Err(e) => Some(e.to_string()),
            };
            let _ = tx.send(BgMsg::SpeechRemoved {
                id,
                error,
                restart_brain,
            });
            unsafe {
                let _ = PostMessageW(Some(HWND(hwnd as *mut _)), WM_APP_EVENT, WPARAM(0), LPARAM(0));
            }
        });
    }

    pub(super) fn setup_qwen_asr_runtime(&mut self) {
        if !self.speech_install.begin_qwen_setup() {
            return;
        }
        let script = std::env::current_exe()
            .ok()
            .and_then(|e| system::qwen_asr_setup_script(&e));
        let Some(script) = script else {
            self.speech_install
                .finish_qwen_setup(false, Some("Could not prepare the Qwen3-ASR setup script.".into()));
            return;
        };
        let base_python = self.brain_python().map(|(py, _)| py);
        let tx = self.bg_tx.clone();
        let hwnd = self.popover.0 as isize;
        std::thread::spawn(move || {
            let ps_exe = std::env::var_os("SystemRoot")
                .map(|r| {
                    std::path::PathBuf::from(r)
                        .join("System32")
                        .join("WindowsPowerShell")
                        .join("v1.0")
                        .join("powershell.exe")
                })
                .filter(|p| p.is_file())
                .unwrap_or_else(|| std::path::PathBuf::from("powershell.exe"));
            let mut cmd = Command::new(&ps_exe);
            cmd.args(["-NoProfile", "-ExecutionPolicy", "Bypass", "-File"])
                .arg(&script)
                .creation_flags(CREATE_NEW_CONSOLE);
            if let Some(ref py) = base_python {
                cmd.arg("-BasePython").arg(py);
            }
            // Never pass Freefall API keys or owner tokens into the external package installer window.
            for account in brain::key_accounts() {
                cmd.env_remove(account);
            }
            cmd.env_remove(brain::VOICE_STT_KEY_ACCOUNT)
                .env_remove(freefall_client_core::owner::OWNER_TOKEN_ENV)
                .env_remove("FREEFALL_APP_KEYS")
                .env_remove("HF_TOKEN")
                .env_remove("HUGGING_FACE_HUB_TOKEN");
            let (ok, error) = match cmd.status() {
                Ok(st) if st.success() => (true, None),
                Ok(_) => (false, Some("Qwen3-ASR runtime setup did not finish.".into())),
                Err(_) => (false, Some("Could not launch PowerShell for Qwen3-ASR setup.".into())),
            };
            let _ = tx.send(BgMsg::QwenSetupEnded { ok, error });
            // SAFETY: wakes UI thread on our own window.
            unsafe {
                let _ = PostMessageW(Some(HWND(hwnd as *mut _)), WM_APP_EVENT, WPARAM(0), LPARAM(0));
            }
        });
    }

    pub(super) fn refresh_app_notes(&mut self) {
        self.run_notes_cli(app_notes::list_args());
    }

    pub(super) fn add_app_note(&mut self, i: usize) {
        let app = self.pages[i].settings.note_app.trim().to_string();
        let note = self.pages[i].settings.note_draft.trim().to_string();
        if app.is_empty() || note.is_empty() {
            return;
        }
        self.pages[i].settings.note_draft.clear();
        self.clear_field(i, FieldId::AppNote);
        self.run_notes_cli(app_notes::add_args(&app, &note));
    }

    pub(super) fn remove_app_note(&mut self, idx: usize) {
        let names: Vec<String> = self.app_notes.app_names().into_iter().map(str::to_string).collect();
        let Some(app) = names.get(idx) else { return };
        self.run_notes_cli(app_notes::remove_args(app));
    }

    fn run_notes_cli(&mut self, args: Vec<String>) {
        let Some((py, flags)) = self.brain_python() else { return };
        let tx = self.bg_tx.clone();
        let hwnd = self.popover.0 as isize;
        std::thread::spawn(move || {
            let res = Command::new(&py)
                .args(&flags)
                .args(&args)
                .creation_flags(CREATE_NO_WINDOW)
                .output();
            let msg = match res {
                Ok(o) => match app_notes::parse(&o.stdout) {
                    Some(ans) if ans.ok => Ok(ans),
                    Some(ans) => Err(ans.error.unwrap_or_else(|| "Could not update app notes.".into())),
                    None => Err("Could not read notes response.".into()),
                },
                Err(e) => Err(e.to_string()),
            };
            let _ = tx.send(BgMsg::AppNotes(msg));
            unsafe {
                let _ = PostMessageW(Some(HWND(hwnd as *mut _)), WM_APP_EVENT, WPARAM(0), LPARAM(0));
            }
        });
    }

    pub(super) fn check_updates(&mut self, manual: bool) {
        if manual {
            self.update_status = Some("Checking for updates\u{2026}".into());
        }
        let Some((py, flags)) = self.brain_python() else {
            if manual {
                self.update_status = Some("Freefall brain runtime not found.".into());
            }
            return;
        };
        let tx = self.bg_tx.clone();
        let hwnd = self.popover.0 as isize;
        let current = env!("CARGO_PKG_VERSION").to_string();
        std::thread::spawn(move || {
            let out = Command::new(&py)
                .args(&flags)
                .args(["-m", "freefall.cli", "update", "check", "--json"])
                .creation_flags(CREATE_NO_WINDOW)
                .output();
            let msg = match out {
                Ok(o) => {
                    let txt = String::from_utf8_lossy(&o.stdout);
                    let parsed = txt
                        .lines()
                        .rev()
                        .find(|l| l.trim_start().starts_with('{'))
                        .and_then(|l| serde_json::from_str::<serde_json::Value>(l).ok());
                    if let Some(v) = parsed {
                        let available = v.get("available").and_then(|b| b.as_bool()).unwrap_or(false);
                        let ver = v.get("latest").and_then(|s| s.as_str()).map(str::to_string);
                        let url = v.get("url").and_then(|s| s.as_str()).map(str::to_string);
                        if available && let Some(ref latest) = ver {
                            BgMsg::UpdateChecked {
                                manual,
                                version: Some(latest.clone()),
                                url,
                                note: format!("Freefall {latest} is available."),
                            }
                        } else {
                            BgMsg::UpdateChecked {
                                manual,
                                version: None,
                                url: None,
                                note: format!("Freefall {current} is up to date."),
                            }
                        }
                    } else {
                        BgMsg::UpdateChecked {
                            manual,
                            version: None,
                            url: None,
                            note: format!("Freefall {current} is up to date."),
                        }
                    }
                }
                Err(_) => BgMsg::UpdateChecked {
                    manual,
                    version: None,
                    url: None,
                    note: "Could not check for updates right now.".into(),
                },
            };
            let _ = tx.send(msg);
            unsafe {
                let _ = PostMessageW(Some(HWND(hwnd as *mut _)), WM_APP_EVENT, WPARAM(0), LPARAM(0));
            }
        });
    }

    pub(super) fn open_update_url(&self) {
        const FALLBACK: &str = "https://github.com/freefall-ai/freefall/releases";
        let url = self
            .update_url
            .as_deref()
            .and_then(|u| crate::ui::open_target::validate_link(u).ok().flatten())
            .filter(|u| u.starts_with("https://"))
            .unwrap_or_else(|| FALLBACK.to_string());
        system::open_settings(&url);
    }

    pub(super) fn drain_bg_messages(&mut self) {
        while let Ok(status) = self.chatgpt_rx.try_recv() {
            self.chatgpt_sign_in = status;
            self.refresh_disclosure();
        }
        while let Ok(msg) = self.bg_rx.try_recv() {
            match msg {
                BgMsg::SpeechStatus { epoch, line } => {
                    if epoch == self.speech_status_gen {
                        self.speech_install.feed_status(&line);
                    }
                }
                BgMsg::SpeechInstallLine { job_id, line } => {
                    if job_id == self.speech_job_id {
                        self.speech_install.feed_install(&line);
                    }
                }
                BgMsg::SpeechInstallEnded { job_id } => {
                    if job_id != self.speech_job_id {
                        continue;
                    }
                    if let Some(mut ch) = self.speech_child.take() {
                        let _ = ch.wait();
                    }
                    if let Some(ready_id) = self.speech_install.ended() {
                        let was_same = self.settings.speech_model == ready_id;
                        self.settings.speech_model = ready_id;
                        self.store.save_settings(&self.settings);
                        if self.model.live {
                            self.set_live(false);
                        }
                        if was_same && self.brain.is_some() {
                            // Force a clean reload & preload of freshly installed/re-imported weights.
                            self.brain_fingerprint = None;
                        }
                        self.brain_settings_changed();
                    }
                }
                BgMsg::SpeechImportPicked { idx, path } => {
                    self.speech_picking = false;
                    if let Some(dir) = path {
                        self.start_speech_import(idx, dir);
                    }
                }
                BgMsg::SpeechRemoved {
                    id,
                    error,
                    restart_brain,
                } => {
                    if let Some(msg) = error {
                        self.speech_install.remove_failed(&id, msg);
                        self.refresh_speech_models();
                    } else {
                        self.speech_install.removed(&id);
                    }
                    if restart_brain {
                        self.brain_failed = false;
                        self.brain_why = None;
                        self.model.brain_note = None;
                        if self.settings.start_brain {
                            self.check_brain();
                        }
                    }
                }
                BgMsg::QwenSetupEnded { ok, error } => {
                    self.speech_install.finish_qwen_setup(ok, error);
                    self.refresh_speech_models();
                    if ok && self.settings.speech_model.starts_with("qwen3-asr:") && self.brain.is_some() {
                        self.brain_fingerprint = None;
                        self.brain_settings_changed();
                    }
                }
                BgMsg::AppNotes(Ok(ans)) => {
                    self.app_notes = ans;
                    self.app_notes_error = None;
                }
                BgMsg::AppNotes(Err(e)) => {
                    self.app_notes_error = Some(e);
                }
                BgMsg::UpdateChecked {
                    manual,
                    version,
                    url,
                    note,
                } => {
                    self.update_url = url;
                    if version.is_some() {
                        self.model.update_note = Some(note.clone());
                        self.update_status = Some(note);
                    } else if manual {
                        self.update_status = Some(note);
                    }
                }
            }
        }
    }

    // ---- Complete Settings tab clicks ----

    pub(super) fn settings_click(&mut self, i: usize, hit: Hit) -> bool {
        match hit {
            Hit::Mode(m) => {
                if m == Mode::Drive && !self.settings.drive_consent {
                    self.pages[i].settings.tab = 3; // Jump to Safety tab
                    self.pages[i].settings.scroll = 0.0;
                    return true;
                }
                self.model.mode = m;
                self.settings.mode = m;
                self.store.save_settings(&self.settings);
                self.reset_session();
            }
            Hit::Speed(n) => {
                self.settings.speed = match n {
                    0 => 0.0,
                    1 => 0.5,
                    _ => 1.0,
                };
                self.store.save_settings(&self.settings);
            }
            Hit::CursorSpeed(n) => {
                self.settings.cursor_speed = match n {
                    0 => CursorSpeed::Slow,
                    2 => CursorSpeed::Fast,
                    _ => CursorSpeed::Normal,
                };
                self.cursor_speed_bits
                    .store(self.settings.cursor_speed.factor().to_bits(), Ordering::Relaxed);
                self.store.save_settings(&self.settings);
            }
            Hit::PointerTolerance(n) => {
                self.settings.pointer_tolerance = match n {
                    0 => PointerTolerance::Sensitive,
                    2 => PointerTolerance::Assistive,
                    _ => PointerTolerance::Standard,
                };
                self.store.save_settings(&self.settings);
                self.reset_session();
            }
            Hit::CountdownStep(delta) => {
                let next = (self.settings.countdown as i32 + delta as i32).clamp(1, 10) as u8;
                self.settings.countdown = next;
                self.model.confirm_countdown_s = next as f64;
                self.store.save_settings(&self.settings);
            }
            Hit::PickMicrophone => {
                let mics = audio::list_microphones();
                let mut items: Vec<&str> = vec!["System default"];
                items.extend(mics.iter().map(String::as_str));
                let cur = match self.settings.microphone.as_deref() {
                    None | Some("") => Some(0),
                    Some(name) => mics.iter().position(|m| m.eq_ignore_ascii_case(name)).map(|k| k + 1),
                };
                if let Some(sel) = self.popup(i, hit, &items, cur) {
                    self.settings.microphone = if sel == 0 { None } else { mics.get(sel - 1).cloned() };
                    self.store.save_settings(&self.settings);
                    if self.model.live
                        && let Some(tx) = self.worker_tx.clone()
                    {
                        self.mic = None;
                        let level_ref = self.mic_level_bits.clone();
                        let pref = self.settings.microphone.as_deref().unwrap_or("");
                        match MicCapture::start(
                            pref,
                            Box::new(move |pcm, lv| {
                                level_ref.store(lv.to_bits(), Ordering::Relaxed);
                                let _ = tx.send(WorkerCmd::AudioChunk(pcm));
                            }),
                        ) {
                            Ok(cap) => self.mic = Some(cap),
                            Err(e) => self.model.notice = Some(e),
                        }
                    }
                }
            }
            Hit::PickVoiceLanguage => {
                let names: Vec<&str> = brain::VOICE_LANGUAGES.iter().map(|(_, n)| *n).collect();
                let cur = brain::VOICE_LANGUAGES
                    .iter()
                    .position(|(c, _)| *c == self.settings.voice_language);
                if let Some(sel) = self.popup(i, hit, &names, cur)
                    && let Some(&(code, _)) = brain::VOICE_LANGUAGES.get(sel)
                {
                    self.settings.voice_language = code.to_string();
                    self.store.save_settings(&self.settings);
                    self.brain_settings_changed();
                }
            }
            Hit::PickLiveProvider => {
                let names: Vec<&str> = brain::LIVE_PROVIDERS.iter().map(|(_, label)| *label).collect();
                let cur = brain::LIVE_PROVIDERS
                    .iter()
                    .position(|(spec, _)| spec.eq_ignore_ascii_case(self.settings.live_provider.trim()));
                if let Some(sel) = self.popup(i, hit, &names, cur)
                    && let Some(&(spec, _)) = brain::LIVE_PROVIDERS.get(sel)
                    && !self.settings.live_provider.eq_ignore_ascii_case(spec)
                {
                    self.settings.live_provider = spec.to_string();
                    self.store.save_settings(&self.settings);
                    self.brain_settings_changed();
                }
            }
            Hit::PickVoiceSttProvider => {
                let flushed = self.flush_voice_stt_fields(i);
                let names: Vec<&str> = VoiceSttProvider::ALL.iter().map(|p| p.title()).collect();
                let cur = VoiceSttProvider::ALL
                    .iter()
                    .position(|p| *p == self.settings.voice_stt_provider);
                let mut changed = flushed;
                if let Some(sel) = self.popup(i, hit, &names, cur)
                    && let Some(&prov) = VoiceSttProvider::ALL.get(sel)
                    && self.settings.voice_stt_provider != prov
                {
                    self.settings.voice_stt_provider = prov;
                    self.store.save_settings(&self.settings);
                    changed = true;
                }
                if changed {
                    self.brain_settings_changed();
                }
            }
            Hit::SaveVoiceSttKey => self.save_voice_stt_key(i),
            Hit::ReplaceVoiceSttKey => {
                if let Some(pg) = self.pages.get_mut(i) {
                    pg.settings.voice_key_draft.begin_replacement();
                }
                self.layout_page(i);
                self.focus_field(i, FieldId::VoiceSttKey);
            }
            Hit::CancelVoiceSttKeyReplace => {
                if let Some(pg) = self.pages.get_mut(i) {
                    pg.settings.voice_key_draft.clear();
                }
                self.clear_field(i, FieldId::VoiceSttKey);
            }
            Hit::RemoveVoiceSttKey => self.remove_voice_stt_key(i),
            Hit::ResetVoiceStt => self.reset_voice_stt(i),
            Hit::PickVoiceEngine => {
                let items = ["On this PC", "OpenAI (cloud)"];
                let cur = Some(usize::from(self.settings.voice_engine == VoiceEngine::OpenAI));
                if let Some(sel) = self.popup(i, hit, &items, cur) {
                    self.settings.voice_engine = if sel == 1 {
                        VoiceEngine::OpenAI
                    } else {
                        VoiceEngine::System
                    };
                    self.settings.voice_name.clear();
                    self.store.save_settings(&self.settings);
                    self.refresh_disclosure();
                }
            }
            Hit::PickVoiceName => {
                let voices: Vec<String> = match self.settings.voice_engine {
                    VoiceEngine::System => speech::list_system_voices(),
                    VoiceEngine::OpenAI => CLOUD_VOICES.iter().map(|s| s.to_string()).collect(),
                };
                let mut items: Vec<&str> = vec!["Default"];
                items.extend(voices.iter().map(String::as_str));
                let cur = if self.settings.voice_name.is_empty() {
                    Some(0)
                } else {
                    voices
                        .iter()
                        .position(|v| v.eq_ignore_ascii_case(&self.settings.voice_name))
                        .map(|k| k + 1)
                };
                if let Some(sel) = self.popup(i, hit, &items, cur) {
                    self.settings.voice_name = if sel == 0 {
                        String::new()
                    } else {
                        voices.get(sel - 1).cloned().unwrap_or_default()
                    };
                    self.store.save_settings(&self.settings);
                }
            }
            Hit::VoiceRate(n) => {
                self.settings.voice_rate = match n {
                    0 => 0.2,
                    2 => 0.8,
                    _ => 0.5,
                };
                self.store.save_settings(&self.settings);
            }
            Hit::TestVoice => self.play_test_reply(None),
            Hit::DownloadSpeechModel(idx) => self.install_speech_model(idx),
            Hit::ImportSpeechModel(idx) => self.pick_speech_model_import(i, idx),
            Hit::UseSpeechModel(idx) => {
                if let Some(sm) = LOCAL_SPEECH_MODELS.get(idx) {
                    self.settings.speech_model = sm.id.to_string();
                    self.store.save_settings(&self.settings);
                    if self.model.live {
                        self.set_live(false);
                    }
                    self.brain_settings_changed();
                }
            }
            Hit::CancelSpeechDownload => self.cancel_speech_download(),
            Hit::RemoveSpeechModel(idx) => self.remove_speech_model(idx),
            Hit::SetupQwenAsrRuntime => self.setup_qwen_asr_runtime(),
            Hit::CheckChatGpt => self.check_chatgpt_plan(),
            Hit::RecordShortcut(slot) => {
                self.pages[i].settings.recording_shortcut = Some(slot);
            }
            Hit::ClearShortcut(slot) => {
                match slot {
                    1 => self.settings.open_shortcut = None,
                    2 => self.settings.stop_shortcut = None,
                    _ => {}
                }
                self.store.save_settings(&self.settings);
                self.register_shortcuts();
            }
            Hit::RestoreTalkShortcut => {
                self.settings.talk_shortcut = Some(ShortcutSpec::DEFAULT_TALK);
                self.store.save_settings(&self.settings);
                self.register_shortcuts();
            }
            Hit::CaptureScope(private) => {
                self.settings.capture_mode = if private { CaptureMode::App } else { CaptureMode::Screen };
                self.store.save_settings(&self.settings);
                self.sync_capture_model();
                self.sync_draw_overlay_capture();
                self.sync_capture_affinity();
                self.reset_session();
            }
            Hit::PickPrivateApp => self.pick_private_app(i, hit),
            Hit::ClearMemory => {
                self.memory.clear();
                self.sync_memory_to_worker();
            }
            Hit::PickNoteApp => {
                let current_note_app = self
                    .pages
                    .get(i)
                    .map(|p| p.settings.note_app.clone())
                    .unwrap_or_default();
                let apps = system::running_apps(&current_note_app);
                let mut items: Vec<&str> = vec!["Choose a running app"];
                items.extend(apps.iter().map(String::as_str));
                let cur = if current_note_app.is_empty() {
                    Some(0)
                } else {
                    apps.iter()
                        .position(|a| a.eq_ignore_ascii_case(&current_note_app))
                        .map(|k| k + 1)
                };
                if let Some(sel) = self.popup(i, hit, &items, cur)
                    && let Some(pg) = self.pages.get_mut(i)
                {
                    pg.settings.note_app = if sel == 0 {
                        String::new()
                    } else {
                        apps.get(sel - 1).cloned().unwrap_or_default()
                    };
                }
            }
            Hit::AddAppNote => self.add_app_note(i),
            Hit::RemoveAppNote(idx) => self.remove_app_note(idx),
            Hit::OpenPermission(n) => {
                if let Some(uri) = crate::ui::onboarding::PERMISSIONS.get(n).and_then(|p| p.settings) {
                    system::open_settings(uri);
                }
            }
            Hit::CheckUpdates => self.check_updates(true),
            Hit::Tab(t) => {
                if self.pages[i].settings.tab == 1 && t != 1 {
                    let changed = self.flush_voice_stt_fields(i);
                    self.pages[i].settings.voice_key_draft.clear();
                    if changed {
                        self.brain_settings_changed();
                    }
                }
                if self.pages[i].settings.tab == 2 && t != 2 {
                    let changed =
                        brain::is_custom_provider(&self.settings.provider) && self.flush_custom_model_fields(i);
                    self.pages[i].settings.draft.clear();
                    if changed {
                        self.brain_settings_changed();
                    }
                }
                self.pages[i].settings.tab = t;
                self.pages[i].settings.scroll = 0.0;
                self.pages[i].settings.recording_shortcut = None;
                if t == 1 {
                    self.refresh_speech_models();
                } else if t == 2 {
                    if let Some(acc) = brain::provider(&self.settings.provider).key_account
                        && let Some(idx) = brain::key_accounts().iter().position(|a| *a == acc)
                    {
                        self.pages[i].settings.key_account = idx;
                        self.pages[i].settings.draft.clear();
                    }
                    if self.chatgpt_sign_in == brain::ChatGptSignIn::Unchecked {
                        self.check_chatgpt_plan();
                    }
                } else if t == 5 {
                    self.refresh_app_notes();
                }
            }
            _ => return false,
        }
        true
    }

    pub(super) fn on_page_opened(&mut self, kind: PageKind) {
        if kind == PageKind::Settings {
            self.refresh_speech_models();
            self.refresh_app_notes();
        }
    }
}

fn register_spec(hwnd: HWND, id: i32, spec: ShortcutSpec) -> windows::core::Result<()> {
    let mut mods = MOD_NOREPEAT;
    if spec.ctrl {
        mods |= MOD_CONTROL;
    }
    if spec.alt {
        mods |= MOD_ALT;
    }
    if spec.shift {
        mods |= MOD_SHIFT;
    }
    if spec.win {
        mods |= MOD_WIN;
    }
    // SAFETY: register a hotkey on our own message window.
    unsafe { RegisterHotKey(Some(hwnd), id, HOT_KEY_MODIFIERS(mods.0), spec.vk as u32) }
}
