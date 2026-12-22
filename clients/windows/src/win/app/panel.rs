//! Narrow, asynchronous boundary between the embedded SL UI and native operations.
use super::*;
use crate::providers;
use std::cell::Cell;
use std::collections::VecDeque;

pub(super) const WM_APP_EXIT: u32 = WM_APP + 4;
thread_local! {
    static MAIN:Cell<HWND> = Cell::new(HWND::default());
    static QUEUE:RefCell<VecDeque<Value>>= const { RefCell::new(VecDeque::new()) };
    static SMOKE:Cell<bool> = const { Cell::new(false) };
}
pub(super) fn set_main(h: HWND) {
    MAIN.set(h);
}
pub(super) fn smoke_passed() -> bool {
    SMOKE.get()
}
pub(super) fn take_web() -> Option<Value> {
    QUEUE.with_borrow_mut(VecDeque::pop_front)
}
pub(super) fn enqueue_web(value: Value) {
    // Native dialogs must run outside a WebView2 callback.
    QUEUE.with_borrow_mut(|q| {
        if q.len() < 16 && unsafe { PostMessageW(Some(MAIN.get()), WM_WEB, WPARAM(0), LPARAM(0)) }.is_ok() {
            q.push_back(value);
        }
    });
}
fn close(ui: &Ui) {
    unsafe {
        let _ = PostMessageW(Some(ui.main), WM_APP_EXIT, WPARAM(0), LPARAM(0));
    }
}
fn publish(ui: &Ui, saved: bool) {
    let s = &ui.settings;
    let key = providers::key_env(&s.model).is_some_and(|env| read_key(env).is_some());
    ui.panel.post(
        &json!({"event":"state","model":s.model,"private":s.private,"speak":s.speak,
        "key":key,"providers":providers::catalog(),"shortcut":ui.hotkey,"saved":saved,"smoke":ui.smoke}),
    );
}
fn reject(ui: &Ui, error: &str) {
    ui.panel.post(&json!({"event":"refused","text":error}));
}
fn save(ui: &mut Ui, request: &Value) -> Result<(), String> {
    let model = request["model"].as_str().ok_or("Missing model")?;
    providers::validate(model)?;
    let private = request["private"].as_str().ok_or("Missing scope")?.trim();
    if private.len() > 512
        || private.chars().any(|c| c.is_control() || r#"\/:*?"<>|"#.contains(c))
        || private.eq_ignore_ascii_case(".exe")
    {
        return Err("Use an executable name, e.g. notepad.exe".into());
    }
    let private = if private.to_ascii_lowercase().ends_with(".exe") {
        &private[..private.len() - 4]
    } else {
        private
    };
    let key = request["key"].as_str().unwrap_or("").trim();
    if !key.is_empty() {
        if key.len() > 2048 || key.chars().any(|c| c.is_control() || c.is_whitespace()) {
            return Err("Invalid API key".into());
        }
        let env = providers::key_env(model).ok_or("This model does not use a key")?;
        write_key(env, key)?;
    }
    let next = Settings {
        model: model.into(),
        private: private.into(),
        speak: request["speak"].as_bool().unwrap_or(false),
        ..Default::default()
    };
    save_settings(&next)?;
    if !next.speak {
        let _ = ui.voice.send(None);
    }
    ui.settings = next;
    publish(ui, true);
    Ok(())
}

pub(super) fn stop_recorder(ui: &mut Ui) {
    if let Some(flag) = ui.talking.take() {
        flag.store(true, Ordering::Relaxed);
    }
    ui.recording_since = None;
    if let Some(thread) = ui.recorder.take() {
        let _ = thread.join();
    }
    unsafe {
        let _ = KillTimer(Some(ui.main), TIMER_TALK);
    }
}

fn approval(ui: &Ui, settings: &Settings, voice: bool) -> bool {
    let provider = settings.provider();
    let scope = if !settings.private.is_empty() {
        settings.private.as_str()
    } else if settings.mode == Mode::Background {
        "the previous application"
    } else {
        "the entire primary display"
    };
    let audio = if voice {
        " This includes your voice recording."
    } else {
        ""
    };
    let action = match settings.mode {
        Mode::Drive => "Drive will control your mouse and keyboard during this task. Move your mouse to take over.",
        Mode::Background => "Freefall can act in the selected app in the background.",
        _ => "Freefall will not click or type.",
    };
    let msg = format!(
        "{action}\n\n{provider} will receive your request, screen images and application text.{audio}\nYou will share {scope}.\n\nPress Esc twice to stop. Allow this task?"
    );
    message_box(ui.main, &msg, MB_YESNO | MB_DEFBUTTON2 | MB_ICONWARNING) == IDYES
}

pub(super) fn begin_task(ui: &mut Ui, voice: bool) -> bool {
    let mut s = ui.settings.clone();
    if ui.busy {
        return false;
    }
    if s.model == app::DEMO_MODEL {
        if s.mode != Mode::DryRun || voice {
            reject(ui, "Choose a model first.");
            return false;
        }
    } else {
        if providers::key_env(&s.model).is_some_and(|k| read_key(k).is_none()) {
            reject(ui, "Add your API key in Settings.");
            return false;
        }
        if s.mode == Mode::Background && s.private.is_empty() {
            let name = ui.front.and_then(|h| {
                let (pid, _) = win::probe::owner_of(win::probe::hwnd(h));
                if pid == std::process::id() {
                    return None;
                }
                win::probe::image_path(pid).map(|p| app::app_name(&p))
            });
            let Some(name) = name else {
                reject(ui, "Choose an app in Settings first.");
                return false;
            };
            let mut shown = s.clone();
            shown.private = name;
            if !approval(ui, &shown, voice) {
                reject(ui, "");
                return false;
            }
        } else if !approval(ui, &s, voice) {
            reject(ui, "");
            return false;
        }
        s.disclosed_to = Some(s.provider());
        s.drive_allowed = s.mode == Mode::Drive;
    }
    let _ = ui.voice.send(None);
    draw_ink(ui, app::Ink::Clear);
    if ui.worker.send(ToWorker::Reconfigure(s)).is_err() || ui.worker.send(ToWorker::Target(ui.front)).is_err() {
        reject(ui, "Freefall worker unavailable.");
        return false;
    }
    ui.busy = true;
    if ui.settings.mode == Mode::Drive && !voice {
        unsafe {
            let _ = ShowWindow(ui.main, SW_MINIMIZE);
        }
    }
    true
}

pub(super) fn handle_web(ui: &mut Ui, req: Value) {
    let kind = req["type"].as_str().unwrap_or("");
    if ui.smoke && !matches!(kind, "ready" | "ask" | "smokeDone" | "stop") {
        return;
    }
    match kind {
        "ready" => publish(ui, false),
        "smokeDone" if ui.smoke && !ui.busy => {
            SMOKE.set(req["ok"].as_bool() == Some(true));
            close(ui);
        }
        "quit" => close(ui),
        "talk" if ui.talking.is_some() => finish_talk(ui),
        "talk" if !ui.busy => talk_start(ui, false),
        "stop" if ui.busy => {
            stop_recorder(ui);
            answer_confirm(ui, false);
            draw_ink(ui, app::Ink::Clear);
            let _ = ui.worker.send(ToWorker::Stop);
            let _ = ui.voice.send(None);
        }
        "save" if !ui.busy => {
            if let Err(e) = save(ui, &req) {
                reject(ui, &e)
            }
        }
        "mode" if !ui.busy && !ui.smoke => {
            if let Some(mode) = req["mode"].as_str().and_then(Mode::parse) {
                if ui.settings.model != app::DEMO_MODEL || mode == Mode::DryRun {
                    ui.settings.mode = mode;
                }
            }
        }
        "ask" if !ui.busy => {
            let text = req["text"].as_str().unwrap_or_default().trim();
            if text.is_empty() || text.chars().count() > 4000 {
                reject(ui, "Empty or long request");
                return;
            }
            if !begin_task(ui, false) {
                return;
            }
            if ui.worker.send(ToWorker::Task(text.into())).is_err() {
                ui.busy = false;
                reject(ui, "Worker unavailable");
                return;
            }
            ui.panel.post(&json!({"event":"accepted","text":text}));
        }
        _ => reject(ui, ""),
    }
}
