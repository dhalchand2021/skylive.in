//! The Win32 shell of `freefall-app` (decisions in `crate::app`): the window
//! with the ask field, the notification-area icon, the confirmation pill, the
//! companion, push to talk (WASAPI) and keys in Credential Manager. One worker
//! thread owns the brain session; the window thread only draws and asks.

use std::cell::RefCell;
use std::path::PathBuf;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, Receiver, Sender};
use std::time::{Duration, Instant};

use freefall_client_core::protocol::Mode;
use windows::Win32::Foundation::{COLORREF, HWND, LPARAM, LRESULT, POINT, RECT, WPARAM};
use windows::Win32::Graphics::Gdi::{
    BI_RGB, BITMAPINFO, BITMAPINFOHEADER, BeginPaint, COLOR_BTNFACE, CreateBitmap, CreateDIBSection, CreatePen,
    CreateSolidBrush, DEFAULT_GUI_FONT, DIB_RGB_COLORS, DeleteObject, Ellipse, EndPaint, FillRect, GetStockObject,
    HBRUSH, InvalidateRect, LineTo, MoveToEx, NULL_BRUSH, PAINTSTRUCT, PS_SOLID, Rectangle, SelectObject, SetBkMode,
    SetTextColor, TRANSPARENT, TextOutW,
};
use windows::Win32::Media::Audio::{
    AUDCLNT_BUFFERFLAGS_SILENT, AUDCLNT_SHAREMODE_SHARED, AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM,
    AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY, IAudioCaptureClient, IAudioClient, IMMDeviceEnumerator,
    MMDeviceEnumerator, WAVE_FORMAT_PCM, WAVEFORMATEX, eCapture, eConsole,
};
use windows::Win32::Media::Speech::{ISpVoice, SPF_ASYNC, SPF_IS_NOT_XML, SPF_PURGEBEFORESPEAK, SpVoice};
use windows::Win32::Security::Credentials::{
    CRED_PERSIST_LOCAL_MACHINE, CRED_TYPE_GENERIC, CREDENTIALW, CredFree, CredReadW, CredWriteW,
};
use windows::Win32::System::Com::{CLSCTX_ALL, COINIT_MULTITHREADED, CoCreateInstance, CoInitializeEx};
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::UI::Input::KeyboardAndMouse::{
    GetAsyncKeyState, MOD_CONTROL, MOD_NOREPEAT, MOD_SHIFT, RegisterHotKey, VK_CONTROL, VK_SPACE,
};
use windows::Win32::UI::Shell::{
    NIF_ICON, NIF_MESSAGE, NIF_TIP, NIM_ADD, NIM_DELETE, NOTIFYICONDATAW, Shell_NotifyIconW,
};
use windows::Win32::UI::WindowsAndMessaging::*;
use windows::core::{HSTRING, PCWSTR, w};

use crate::app::{self, Settings, ToUi, ToWorker};
use crate::win;
use serde_json::{Value, json};
use windows::Win32::System::Com::COINIT_APARTMENTTHREADED;
use windows::Win32::UI::HiDpi::{
    DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2, GetDpiForSystem, SetProcessDpiAwarenessContext,
};
mod panel;
mod webhost;
use panel::*;
use webhost::Panel;

const WM_WAKE: u32 = WM_APP + 1;
const WM_TRAY: u32 = WM_APP + 2;
const WM_WEB: u32 = WM_APP + 3;
const ID_STATUS: i32 = 104;
const TIMER_SMOKE: usize = 3;
const ID_NOW: i32 = 201;
const ID_CANCEL: i32 = 202;
const ID_QUIT: usize = 301;
const ID_OPEN: usize = 302;
const TIMER_TALK: usize = 1;
const TIMER_COUNTDOWN: usize = 2;
const HOTKEY_TALK: i32 = 1;
const ENGLISH_US: u16 = 0x0409;
const KEY: COLORREF = COLORREF(0x00FF00FF); // magenta: transparent in the companion

/// The window thread's state (Win32 window procedures are free functions).
struct Ui {
    panel: Panel,
    busy: bool,
    recording_since: Option<Instant>,
    recorder: Option<std::thread::JoinHandle<()>>,
    push_to_talk: bool,
    esc_down: bool,
    last_esc: Option<Instant>,
    hotkey: &'static str,
    smoke: bool,

    main: HWND,
    overlay: HWND,
    /// Guide ink, a click-through window over the whole virtual screen.
    ink: HWND,
    inks: Vec<app::Ink>,
    confirm: HWND,
    worker: Sender<ToWorker>,
    from_worker: Receiver<ToUi>,
    settings: Settings,
    talking: Option<Arc<AtomicBool>>,
    /// The last window in front that was not Freefall's.
    front: Option<isize>,
    /// Text to speak, or None to stop speaking.
    voice: Sender<Option<String>>,
    post: Arc<dyn Fn(ToUi) + Send + Sync>,
    pending: Option<(Sender<bool>, Instant, String)>,
    point: Option<([f64; 2], String)>,
}

thread_local! {
    static UI: RefCell<Option<Ui>> = const { RefCell::new(None) };
}

/// The window state, unless a handler up the stack has it: setting a
/// control's text or a message box re-enters the window procedure, and those
/// nested notifications are skipped (worker messages wait in the channel).
fn with_ui<R>(f: impl FnOnce(&mut Ui) -> R) -> Option<R> {
    UI.with(|u| u.try_borrow_mut().ok().and_then(|mut ui| ui.as_mut().map(f)))
}

fn settings_path() -> Option<PathBuf> {
    Some(
        PathBuf::from(std::env::var_os("APPDATA")?)
            .join("Freefall")
            .join("desktop.txt"),
    )
}

fn load_settings() -> Settings {
    settings_path()
        .and_then(|p| std::fs::read_to_string(p).ok())
        .map(|t| Settings::parse(&t))
        .unwrap_or_default()
}

fn save_settings(s: &Settings) -> Result<(), String> {
    let path = settings_path().ok_or("APPDATA is missing")?;
    let dir = path.parent().ok_or("No settings directory")?;
    std::fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    std::fs::write(path, s.format()).map_err(|e| e.to_string())
}

// ------------------------------------------------------------ Credential Manager

fn credential_target(env: &str) -> HSTRING {
    HSTRING::from(format!("{}{env}", app::CREDENTIAL_PREFIX))
}

/// A saved key, read only to hand it to the brain this app starts.
pub fn read_key(env: &str) -> Option<String> {
    let target = credential_target(env);
    let mut cred: *mut CREDENTIALW = std::ptr::null_mut();
    // SAFETY: valid target string; the credential is freed with CredFree.
    unsafe {
        CredReadW(&target, CRED_TYPE_GENERIC, None, &mut cred).ok()?;
        let c = &*cred;
        let key = if c.CredentialBlob.is_null() || c.CredentialBlobSize == 0 {
            None
        } else {
            let bytes = std::slice::from_raw_parts(c.CredentialBlob, c.CredentialBlobSize as usize);
            String::from_utf8(bytes.to_vec()).ok()
        };
        CredFree(cred as *const _);
        key
    }
}

fn write_key(env: &str, key: &str) -> Result<(), String> {
    let target = credential_target(env);
    let mut blob = key.as_bytes().to_vec();
    let cred = CREDENTIALW {
        Type: CRED_TYPE_GENERIC,
        TargetName: windows::core::PWSTR(target.as_ptr() as *mut u16),
        CredentialBlobSize: blob.len() as u32,
        CredentialBlob: blob.as_mut_ptr(),
        Persist: CRED_PERSIST_LOCAL_MACHINE,
        ..Default::default()
    };
    // SAFETY: every pointer in `cred` outlives the call.
    unsafe { CredWriteW(&cred, 0) }.map_err(|e| format!("Credential Manager: {e}"))
}

mod worker;
use worker::worker;

// ------------------------------------------------------------ spoken replies

/// Speak replies with the Windows voice (SAPI): on this computer, no network.
/// Each reply is queued after the last; `None` stops at once.
fn speaker(rx: Receiver<Option<String>>) {
    // SAFETY: a COM object used on this thread only.
    unsafe {
        let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
        let Ok(voice) = CoCreateInstance::<_, ISpVoice>(&SpVoice, None, CLSCTX_ALL) else {
            return;
        };
        for msg in rx {
            let _ = match msg {
                Some(text) => voice.Speak(&HSTRING::from(text), (SPF_ASYNC.0 | SPF_IS_NOT_XML.0) as u32, None),
                None => voice.Speak(PCWSTR::null(), (SPF_ASYNC.0 | SPF_PURGEBEFORESPEAK.0) as u32, None),
            };
        }
    }
}

// --------------------------------------------------------------- push to talk

/// Record the default microphone as PCM16 24 kHz mono (Windows converts)
/// until `stop`, handing each chunk to `sink`.
fn record(stop: Arc<AtomicBool>, sink: Sender<ToWorker>) -> Result<(), String> {
    let e = |what: &'static str| move |err: windows::core::Error| format!("microphone: {what}: {err}");
    // SAFETY: COM calls on this thread's apartment; buffers are read only
    // between GetBuffer and ReleaseBuffer.
    unsafe {
        let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
        let devices: IMMDeviceEnumerator =
            CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL).map_err(e("devices"))?;
        let device = devices
            .GetDefaultAudioEndpoint(eCapture, eConsole)
            .map_err(e("no microphone"))?;
        let client: IAudioClient = device.Activate(CLSCTX_ALL, None).map_err(e("activate"))?;
        let format = WAVEFORMATEX {
            wFormatTag: WAVE_FORMAT_PCM as u16,
            nChannels: 1,
            nSamplesPerSec: 24_000,
            nAvgBytesPerSec: 48_000,
            nBlockAlign: 2,
            wBitsPerSample: 16,
            cbSize: 0,
        };
        client
            .Initialize(
                AUDCLNT_SHAREMODE_SHARED,
                AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM | AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY,
                1_000_000, // 100 ms, in 100 ns units
                0,
                &format,
                None,
            )
            .map_err(e("format"))?;
        let capture: IAudioCaptureClient = client.GetService().map_err(e("capture"))?;
        client.Start().map_err(e("start"))?;
        while !stop.load(Ordering::Relaxed) {
            std::thread::sleep(Duration::from_millis(20));
            while capture.GetNextPacketSize().map_err(e("read"))? > 0 {
                let (mut data, mut frames, mut flags) = (std::ptr::null_mut(), 0u32, 0u32);
                capture
                    .GetBuffer(&mut data, &mut frames, &mut flags, None, None)
                    .map_err(e("read"))?;
                let bytes = frames as usize * 2;
                let chunk = if flags & AUDCLNT_BUFFERFLAGS_SILENT.0 as u32 != 0 || data.is_null() {
                    vec![0u8; bytes]
                } else {
                    std::slice::from_raw_parts(data, bytes).to_vec()
                };
                capture.ReleaseBuffer(frames).map_err(e("read"))?;
                if !chunk.is_empty() {
                    let _ = sink.send(ToWorker::Audio(chunk));
                }
            }
        }
        let _ = client.Stop();
    }
    Ok(())
}

/// Remember the app in front, unless it is one of Freefall's own windows.
fn note_front(ui: &mut Ui) {
    // SAFETY: plain window queries.
    let h = unsafe { GetForegroundWindow() };
    let own = [ui.main, ui.confirm, ui.overlay];
    if !h.0.is_null() && !own.contains(&h) && unsafe { GetAncestor(h, GA_ROOTOWNER) } != ui.main {
        ui.front = Some(h.0 as isize);
    }
}

fn talk_start(ui: &mut Ui, push_to_talk: bool) {
    if ui.smoke || ui.busy || ui.talking.is_some() {
        return;
    }
    note_front(ui);
    if !matches!(
        ui.settings.model.split(':').next(),
        Some("openai" | "gemini" | "deepseek")
    ) {
        ui.panel.post(&json!({"event":"voiceHelp"}));
        return;
    }
    if !begin_task(ui, true) {
        return;
    }
    if push_to_talk && unsafe { GetAsyncKeyState(VK_SPACE.0 as i32) >= 0 || GetAsyncKeyState(VK_CONTROL.0 as i32) >= 0 }
    {
        ui.panel
            .post(&json!({"event":"status","text":"Press the talk shortcut again and hold it."}));
        let _ = ui.worker.send(ToWorker::Stop);
        return;
    }
    let stop = Arc::new(AtomicBool::new(false));
    let (flag, sink) = (stop.clone(), ui.worker.clone());
    let report = ui.post.clone();
    ui.recorder = Some(std::thread::spawn(move || {
        if let Err(e) = record(flag, sink.clone()) {
            report(ToUi::Line(format!("{e}. Check Settings > Privacy > Microphone.")));
            let _ = sink.send(ToWorker::Stop);
        }
    }));
    ui.talking = Some(stop);
    ui.recording_since = Some(Instant::now());
    ui.push_to_talk = push_to_talk;
    ui.last_esc = None;
    ui.esc_down = false;
    ui.panel.post(&json!({"event":"listening"}));
    unsafe { SetTimer(Some(ui.main), TIMER_TALK, 30, None) };
}

fn talk_poll(ui: &mut Ui) {
    // SAFETY: plain key state reads.
    let held = unsafe { GetAsyncKeyState(VK_SPACE.0 as i32) < 0 && GetAsyncKeyState(VK_CONTROL.0 as i32) < 0 };
    let esc = unsafe { GetAsyncKeyState(0x1B) < 0 };
    if esc && !ui.esc_down {
        if ui.last_esc.is_some_and(|when| when.elapsed() < Duration::from_secs(1)) {
            stop_recorder(ui);
            let _ = ui.worker.send(ToWorker::Stop);
            return;
        }
        ui.last_esc = Some(Instant::now());
    }
    ui.esc_down = esc;
    if (!ui.push_to_talk || held)
        && ui
            .recording_since
            .is_some_and(|start| start.elapsed() < Duration::from_secs(110))
    {
        return;
    }
    finish_talk(ui);
}

fn finish_talk(ui: &mut Ui) {
    // SAFETY: our own timer and a plain cursor read.
    unsafe {
        let _ = KillTimer(Some(ui.main), TIMER_TALK);
    }
    if let Some(stop) = ui.talking.take() {
        stop.store(true, Ordering::Relaxed);
        // Keep the Freefall window out of Drive's way before sending audio.
        if ui.settings.mode == Mode::Drive {
            unsafe {
                let _ = ShowWindow(ui.main, SW_MINIMIZE);
            }
        }
        let mut p = POINT::default();
        // SAFETY: valid out pointer.
        // A microphone-button click is not a request to click whatever
        // was underneath the panel. Only a hotkey release carries a point.
        let pointer = if ui.push_to_talk {
            unsafe { GetCursorPos(&mut p) }.ok().map(|_| [p.x as f64, p.y as f64])
        } else {
            None
        };
        let recorder = ui.recorder.take();
        let worker = ui.worker.clone();
        std::thread::spawn(move || {
            if let Some(thread) = recorder {
                let _ = thread.join();
            }
            let _ = worker.send(ToWorker::AudioEnd(pointer));
        });
        ui.panel.post(&json!({"event":"status","text":"Transcribing"}));
    }
}

// ------------------------------------------------------------------- windows

fn wide(s: &str) -> HSTRING {
    HSTRING::from(s)
}

fn control(parent: HWND, class: PCWSTR, text: &str, style: u32, ex: WINDOW_EX_STYLE, r: [i32; 4], id: i32) -> HWND {
    // SAFETY: a child window of our own top-level window.
    let h = unsafe {
        CreateWindowExW(
            ex,
            class,
            &wide(text),
            WINDOW_STYLE(style) | WS_CHILD | WS_VISIBLE,
            r[0],
            r[1],
            r[2],
            r[3],
            Some(parent),
            Some(HMENU(id as usize as *mut _)),
            None,
            None,
        )
    }
    .unwrap_or_default();
    // SAFETY: the stock GUI font, never deleted.
    unsafe {
        let font = GetStockObject(DEFAULT_GUI_FONT);
        SendMessageW(h, WM_SETFONT, Some(WPARAM(font.0 as usize)), Some(LPARAM(1)));
    }
    h
}

fn item(parent: HWND, id: i32) -> HWND {
    // SAFETY: a child of our own window, or null.
    unsafe { GetDlgItem(Some(parent), id) }.unwrap_or_default()
}

fn set_text(parent: HWND, id: i32, text: &str) {
    // SAFETY: a child of our own window.
    unsafe {
        let _ = SetWindowTextW(item(parent, id), &wide(text));
    }
}

fn message_box(owner: HWND, text: &str, style: MESSAGEBOX_STYLE) -> MESSAGEBOX_RESULT {
    // SAFETY: plain strings, our own window as owner.
    unsafe {
        MessageBoxExW(
            Some(owner),
            &wide(text),
            w!("Freefall"),
            style | MB_SETFOREGROUND,
            ENGLISH_US,
        )
    }
}

fn answer_confirm(ui: &mut Ui, approved: bool) {
    if let Some((reply, deadline, _)) = ui.pending.take() {
        let _ = reply.send(approved && Instant::now() < deadline && ui.busy);
    }
    // SAFETY: our own windows.
    unsafe {
        let _ = KillTimer(Some(ui.main), TIMER_COUNTDOWN);
        let _ = ShowWindow(ui.confirm, SW_HIDE);
    }
}

fn countdown_tick(ui: &mut Ui) {
    let Some((_, until, summary)) = &ui.pending else { return };
    let left = until.saturating_duration_since(Instant::now()).as_secs_f64();
    if left <= 0.0 {
        return answer_confirm(ui, false); // as on macOS: no choice, not done
    }
    let text = app::countdown_text(summary, left);
    set_text(ui.confirm, ID_STATUS, &text);
}

fn show_confirm(ui: &mut Ui, summary: String, seconds: f64, reply: Sender<bool>) {
    if let Some((old, _, _)) = ui.pending.take() {
        let _ = old.send(false);
    }
    ui.pending = Some((reply, Instant::now() + Duration::from_secs_f64(seconds), summary));
    countdown_tick(ui);
    // SAFETY: our own windows and timer.
    unsafe {
        let _ = ShowWindow(ui.confirm, SW_SHOWNOACTIVATE);
        let _ = SetWindowPos(
            ui.confirm,
            Some(HWND_TOPMOST),
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
        );
        SetTimer(Some(ui.main), TIMER_COUNTDOWN, 200, None);
    }
}

fn show_point(ui: &mut Ui, at: Option<[f64; 2]>, line: String) {
    ui.point = at.map(|p| (p, line));
    // SAFETY: our own layered window.
    unsafe {
        match &ui.point {
            Some((p, _)) => {
                let _ = SetWindowPos(
                    ui.overlay,
                    Some(HWND_TOPMOST),
                    p[0] as i32 - 14,
                    p[1] as i32 - 14,
                    360,
                    32,
                    SWP_NOACTIVATE | SWP_SHOWWINDOW,
                );
                let _ = InvalidateRect(Some(ui.overlay), None, true);
            }
            None => {
                let _ = ShowWindow(ui.overlay, SW_HIDE);
            }
        }
    }
}

fn drain_worker(ui: &mut Ui) {
    while let Ok(m) = ui.from_worker.try_recv() {
        match m {
            ToUi::Status(s) => ui.panel.post(&json!({"event":"status","text":s})),
            ToUi::Line(l) if !l.is_empty() => ui.panel.post(&json!({"event":"line","text":l})),
            ToUi::Say(text) => {
                ui.panel.post(&json!({"event":"say","text":text}));
                if ui.settings.speak {
                    let _ = ui.voice.send(Some(text));
                }
            }
            ToUi::Line(_) => {}
            ToUi::Point(at, line) => show_point(ui, at, line),
            ToUi::Confirm {
                summary,
                seconds,
                reply,
            } => {
                if ui.busy {
                    show_confirm(ui, summary, seconds, reply)
                } else {
                    let _ = reply.send(false);
                }
            }
            ToUi::Idle => {
                stop_recorder(ui);
                ui.busy = false;
                answer_confirm(ui, false);
                show_point(ui, None, String::new());
                ui.panel.post(&json!({"event":"idle"}));
                if ui.settings.mode == Mode::Drive && unsafe { IsIconic(ui.main).as_bool() } {
                    unsafe {
                        let _ = ShowWindow(ui.main, SW_RESTORE);
                    }
                }
            }
            ToUi::Ink(ink) => draw_ink(ui, ink),
        }
    }
}

fn toggle_main(main: HWND) {
    // SAFETY: our own window; shown above the notification area.
    unsafe {
        if IsWindowVisible(main).as_bool() {
            let _ = ShowWindow(main, SW_HIDE);
            return;
        }
        let mut area = RECT::default();
        let _ = SystemParametersInfoW(
            SPI_GETWORKAREA,
            0,
            Some(&mut area as *mut _ as *mut _),
            Default::default(),
        );
        let mut r = RECT::default();
        let _ = GetWindowRect(main, &mut r);
        let (w, h) = (r.right - r.left, r.bottom - r.top);
        let _ = SetWindowPos(
            main,
            Some(HWND_NOTOPMOST),
            area.right - w.min(area.right - area.left - 24) - 12,
            area.bottom - h.min(area.bottom - area.top - 24) - 12,
            w.min(area.right - area.left - 24),
            h.min(area.bottom - area.top - 24),
            SWP_NOACTIVATE,
        );
        let _ = ShowWindow(main, SW_SHOW);
        let _ = SetForegroundWindow(main);
        with_ui(|ui| ui.panel.focus());
    }
}

fn tray_menu(main: HWND) {
    // SAFETY: a popup menu of ours, destroyed after use.
    unsafe {
        let Ok(menu) = CreatePopupMenu() else { return };
        let _ = AppendMenuW(menu, MF_STRING, ID_OPEN, w!("Open Freefall"));
        let _ = AppendMenuW(menu, MF_STRING, ID_QUIT, w!("Quit"));
        let mut p = POINT::default();
        let _ = GetCursorPos(&mut p);
        let _ = SetForegroundWindow(main);
        let chosen = TrackPopupMenu(menu, TPM_RETURNCMD | TPM_NONOTIFY, p.x, p.y, Some(0), main, None).0 as usize;
        let _ = DestroyMenu(menu);
        match chosen {
            ID_OPEN => toggle_main(main),
            ID_QUIT => {
                let _ = DestroyWindow(main);
            }
            _ => {}
        }
    }
}

extern "system" fn main_proc(h: HWND, msg: u32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    match msg {
        WM_ACTIVATE if (wp.0 & 0xFFFF) != 0 && lp.0 != 0 => {
            with_ui(|ui| {
                if ![ui.main, ui.confirm, ui.overlay, ui.ink]
                    .iter()
                    .any(|w| w.0 as isize == lp.0)
                {
                    ui.front = Some(lp.0);
                }
            });
            unsafe { DefWindowProcW(h, msg, wp, lp) }
        }
        WM_WAKE => {
            with_ui(drain_worker);
            LRESULT(0)
        }
        WM_TRAY => {
            match lp.0 as u32 {
                WM_LBUTTONUP => {
                    with_ui(note_front);
                    toggle_main(h)
                }
                WM_RBUTTONUP => tray_menu(h),
                _ => {}
            }
            LRESULT(0)
        }
        WM_WEB => {
            if let Some(value) = take_web() {
                with_ui(|ui| {
                    handle_web(ui, value);
                    drain_worker(ui);
                });
            }
            LRESULT(0)
        }
        WM_SIZE | WM_MOVE => {
            with_ui(|ui| ui.panel.resize(h));
            LRESULT(0)
        }
        WM_DPICHANGED => {
            // SAFETY: WM_DPICHANGED provides the suggested physical window rectangle.
            unsafe {
                let r = &*(lp.0 as *const RECT);
                let _ = SetWindowPos(
                    h,
                    None,
                    r.left,
                    r.top,
                    r.right - r.left,
                    r.bottom - r.top,
                    SWP_NOZORDER | SWP_NOACTIVATE,
                );
            }
            LRESULT(0)
        }
        WM_GETMINMAXINFO => {
            unsafe {
                let info = &mut *(lp.0 as *mut MINMAXINFO);
                info.ptMinTrackSize = POINT { x: 360, y: 440 };
            }
            LRESULT(0)
        }
        WM_APP_EXIT => {
            unsafe {
                let _ = DestroyWindow(h);
            }
            LRESULT(0)
        }
        WM_HOTKEY if wp.0 as i32 == HOTKEY_TALK => {
            with_ui(|ui| talk_start(ui, true));
            LRESULT(0)
        }
        WM_TIMER => {
            match wp.0 {
                TIMER_TALK => with_ui(talk_poll),
                TIMER_SMOKE => {
                    unsafe {
                        let _ = DestroyWindow(h);
                    }
                    None
                }
                TIMER_COUNTDOWN => with_ui(countdown_tick),
                _ => None,
            };
            LRESULT(0)
        }
        WM_CLOSE => {
            with_ui(|ui| {
                draw_ink(ui, app::Ink::Clear);
                if ui.busy {
                    answer_confirm(ui, false);
                    stop_recorder(ui);
                    let _ = ui.worker.send(ToWorker::Stop);
                }
            });
            // Closing the window hides it; Quit is in the icon's menu.
            // SAFETY: our own window.
            unsafe {
                let _ = ShowWindow(h, SW_HIDE);
            }
            LRESULT(0)
        }
        WM_DESTROY => {
            with_ui(|ui| {
                stop_recorder(ui);
                let _ = ui.worker.send(ToWorker::Quit);
                answer_confirm(ui, false);
            });
            // SAFETY: removes our icon, ends the loop.
            unsafe {
                let nid = NOTIFYICONDATAW {
                    cbSize: size_of::<NOTIFYICONDATAW>() as u32,
                    hWnd: h,
                    uID: 1,
                    ..Default::default()
                };
                let _ = Shell_NotifyIconW(NIM_DELETE, &nid);
                PostQuitMessage(0);
            }
            LRESULT(0)
        }
        // SAFETY: default handling for everything else.
        _ => unsafe { DefWindowProcW(h, msg, wp, lp) },
    }
}

extern "system" fn confirm_proc(h: HWND, msg: u32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    match msg {
        WM_COMMAND => {
            let id = (wp.0 & 0xFFFF) as i32;
            with_ui(|ui| answer_confirm(ui, id == ID_NOW));
            LRESULT(0)
        }
        WM_CLOSE => {
            with_ui(|ui| answer_confirm(ui, false));
            LRESULT(0)
        }
        // SAFETY: default handling.
        _ => unsafe { DefWindowProcW(h, msg, wp, lp) },
    }
}

extern "system" fn overlay_proc(h: HWND, msg: u32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    if msg != WM_PAINT {
        // SAFETY: default handling.
        return unsafe { DefWindowProcW(h, msg, wp, lp) };
    }
    let label = with_ui(|ui| ui.point.as_ref().map(|(_, l)| l.clone()))
        .flatten()
        .unwrap_or_default();
    // SAFETY: painting our own window between BeginPaint and EndPaint; GDI
    // objects created here are deleted here.
    unsafe {
        let mut ps = PAINTSTRUCT::default();
        let dc = BeginPaint(h, &mut ps);
        let key = CreateSolidBrush(KEY);
        FillRect(dc, &ps.rcPaint, key);
        let dot = CreateSolidBrush(COLORREF(0x00F5_8A3B)); // BGR: a Freefall blue
        let old = SelectObject(dc, dot.into());
        let _ = Ellipse(dc, 4, 4, 24, 24);
        SelectObject(dc, old);
        SetBkMode(dc, TRANSPARENT);
        SetTextColor(dc, COLORREF(0x0000_0000));
        let font = GetStockObject(DEFAULT_GUI_FONT);
        SelectObject(dc, font);
        let text: Vec<u16> = label.chars().take(48).collect::<String>().encode_utf16().collect();
        let _ = TextOutW(dc, 30, 8, &text);
        let _ = DeleteObject(key.into());
        let _ = DeleteObject(dot.into());
        let _ = EndPaint(h, &ps);
    }
    LRESULT(0)
}

/// `app::icon_pixels` as an icon (32-bit with alpha).
fn freefall_icon(size: i32) -> HICON {
    let px = app::icon_pixels(size as u32);
    let info = BITMAPINFO {
        bmiHeader: BITMAPINFOHEADER {
            biSize: size_of::<BITMAPINFOHEADER>() as u32,
            biWidth: size,
            biHeight: -size, // top row first
            biPlanes: 1,
            biBitCount: 32,
            biCompression: BI_RGB.0,
            ..Default::default()
        },
        ..Default::default()
    };
    // SAFETY: a DIB of size*size 32-bit pixels filled from `px`; both bitmaps
    // are copied into the icon and deleted here.
    unsafe {
        let mut bits = std::ptr::null_mut();
        let Ok(color) = CreateDIBSection(None, &info, DIB_RGB_COLORS, &mut bits, None, 0) else {
            return LoadIconW(None, IDI_APPLICATION).unwrap_or_default();
        };
        std::ptr::copy_nonoverlapping(px.as_ptr(), bits as *mut u32, px.len());
        let mask = CreateBitmap(size, size, 1, 1, None);
        let icon = CreateIconIndirect(&ICONINFO {
            fIcon: true.into(),
            hbmMask: mask,
            hbmColor: color,
            ..Default::default()
        });
        let _ = DeleteObject(color.into());
        let _ = DeleteObject(mask.into());
        icon.unwrap_or_else(|_| LoadIconW(None, IDI_APPLICATION).unwrap_or_default())
    }
}

/// `[x, y, w, h]` of all monitors together, physical pixels.
fn virtual_screen() -> [i32; 4] {
    // SAFETY: plain metrics.
    unsafe {
        [
            GetSystemMetrics(SM_XVIRTUALSCREEN),
            GetSystemMetrics(SM_YVIRTUALSCREEN),
            GetSystemMetrics(SM_CXVIRTUALSCREEN),
            GetSystemMetrics(SM_CYVIRTUALSCREEN),
        ]
    }
}

/// Add Guide ink (shown until `clear`, the next ask or Stop).
fn draw_ink(ui: &mut Ui, ink: app::Ink) {
    match ink {
        app::Ink::Clear => ui.inks.clear(),
        other => ui.inks.push(other),
    }
    let [x, y, w, h] = virtual_screen();
    // SAFETY: our own layered window.
    unsafe {
        if ui.inks.is_empty() {
            let _ = ShowWindow(ui.ink, SW_HIDE);
        } else {
            let _ = SetWindowPos(ui.ink, Some(HWND_TOPMOST), x, y, w, h, SWP_NOACTIVATE | SWP_SHOWWINDOW);
            let _ = InvalidateRect(Some(ui.ink), None, true);
        }
    }
}

extern "system" fn ink_proc(h: HWND, msg: u32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    if msg != WM_PAINT {
        // SAFETY: default handling.
        return unsafe { DefWindowProcW(h, msg, wp, lp) };
    }
    let inks = with_ui(|ui| ui.inks.clone()).unwrap_or_default();
    let [ox, oy, _, _] = virtual_screen();
    let p = |q: [f64; 2]| (q[0] as i32 - ox, q[1] as i32 - oy);
    // SAFETY: painting our own window between BeginPaint and EndPaint; the
    // pen is created and deleted here, the null brush is a stock object.
    unsafe {
        let mut ps = PAINTSTRUCT::default();
        let dc = BeginPaint(h, &mut ps);
        let key = CreateSolidBrush(KEY);
        FillRect(dc, &ps.rcPaint, key);
        let pen = CreatePen(PS_SOLID, 4, COLORREF(0x00F5_8A3B));
        let old_pen = SelectObject(dc, pen.into());
        let old_brush = SelectObject(dc, GetStockObject(NULL_BRUSH));
        for ink in &inks {
            match *ink {
                app::Ink::Circle { center, radius } => {
                    let ((x, y), r) = (p(center), radius as i32);
                    let _ = Ellipse(dc, x - r, y - r, x + r, y + r);
                }
                app::Ink::Arrow { from, to } => {
                    let ((x1, y1), (x2, y2)) = (p(from), p(to));
                    let _ = MoveToEx(dc, x1, y1, None);
                    let _ = LineTo(dc, x2, y2);
                    // The head: two 14 px strokes at 30 degrees from the shaft.
                    let back = ((y1 - y2) as f64).atan2((x1 - x2) as f64);
                    for turn in [-0.52, 0.52] {
                        let a = back + turn;
                        let _ = MoveToEx(dc, x2, y2, None);
                        let _ = LineTo(dc, x2 + (14.0 * a.cos()) as i32, y2 + (14.0 * a.sin()) as i32);
                    }
                }
                app::Ink::Highlight { rect } => {
                    let (x, y) = p([rect[0], rect[1]]);
                    let _ = Rectangle(dc, x, y, x + rect[2] as i32, y + rect[3] as i32);
                }
                app::Ink::Clear => {}
            }
        }
        SelectObject(dc, old_brush);
        SelectObject(dc, old_pen);
        let _ = DeleteObject(pen.into());
        let _ = DeleteObject(key.into());
        let _ = EndPaint(h, &ps);
    }
    LRESULT(0)
}

fn register(name: PCWSTR, proc_: WNDPROC, background: HBRUSH) -> Result<(), String> {
    // SAFETY: a class for this module's windows.
    unsafe {
        let instance = GetModuleHandleW(None).map_err(|e| e.to_string())?;
        let class = WNDCLASSW {
            lpfnWndProc: proc_,
            hInstance: instance.into(),
            lpszClassName: name,
            hCursor: LoadCursorW(None, IDC_ARROW).unwrap_or_default(),
            hbrBackground: background,
            ..Default::default()
        };
        if RegisterClassW(&class) == 0 {
            return Err("window class".into());
        }
    }
    Ok(())
}

fn window(
    ex: WINDOW_EX_STYLE,
    class: PCWSTR,
    title: &str,
    style: WINDOW_STYLE,
    r: [i32; 4],
    owner: Option<HWND>,
) -> Result<HWND, String> {
    // SAFETY: a top-level window of a class registered above.
    let h = unsafe {
        CreateWindowExW(
            ex,
            class,
            &wide(title),
            style,
            r[0],
            r[1],
            r[2],
            r[3],
            owner,
            None,
            None,
            None,
        )
    }
    .map_err(|e| e.to_string())?;
    // Freefall's own windows never reach the model's frames.
    // SAFETY: our own window.
    unsafe {
        SetWindowDisplayAffinity(h, WDA_EXCLUDEFROMCAPTURE)
            .map_err(|e| format!("Windows could not exclude the Freefall window from screen capture: {e}"))?;
    }
    Ok(h)
}

/// The app: returns the process exit code.
fn testing() -> bool {
    std::env::args_os().any(|arg| arg == "--smoke-test")
}
pub fn run() -> i32 {
    match run_inner() {
        Ok(()) => 0,
        Err(e) => {
            if testing() {
                eprintln!("{e}");
                return 1;
            }
            // SAFETY: an owner-less message box.
            unsafe { MessageBoxExW(None, &wide(&e), w!("Freefall"), MB_ICONERROR, ENGLISH_US) };
            1
        }
    }
}

fn run_inner() -> Result<(), String> {
    // WebView2 owns an STA on the window thread. Capture uses the worker MTA.
    unsafe {
        let _ = SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
        CoInitializeEx(None, COINIT_APARTMENTTHREADED)
            .ok()
            .map_err(|e| e.to_string())?;
    }
    let smoke = testing();
    let scale = unsafe { GetDpiForSystem() } as i32;
    let settings = if smoke { Settings::default() } else { load_settings() };
    // SAFETY: stock system brush.
    let face = HBRUSH((COLOR_BTNFACE.0 + 1) as usize as *mut _);
    register(w!("FreefallMain"), Some(main_proc), face)?;
    register(w!("FreefallConfirm"), Some(confirm_proc), face)?;
    register(w!("FreefallCompanion"), Some(overlay_proc), HBRUSH::default())?;
    register(w!("FreefallInk"), Some(ink_proc), HBRUSH::default())?;
    let main = window(
        WINDOW_EX_STYLE::default(),
        w!("FreefallMain"),
        "Freefall",
        WS_OVERLAPPEDWINDOW,
        [CW_USEDEFAULT, 0, 594 * scale / 96, 712 * scale / 96],
        None,
    )?;
    let confirm = window(
        WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
        w!("FreefallConfirm"),
        "Freefall asks first",
        WS_POPUP | WS_CAPTION | WS_BORDER,
        [40, 40, 420, 110],
        None,
    )?;
    control(
        confirm,
        w!("STATIC"),
        "",
        0,
        Default::default(),
        [12, 10, 392, 36],
        ID_STATUS,
    );
    control(
        confirm,
        w!("BUTTON"),
        "Cancel",
        BS_PUSHBUTTON as u32 | WS_TABSTOP.0,
        Default::default(),
        [228, 52, 84, 26],
        ID_CANCEL,
    );
    control(
        confirm,
        w!("BUTTON"),
        "Allow",
        BS_PUSHBUTTON as u32 | WS_TABSTOP.0,
        Default::default(),
        [318, 52, 84, 26],
        ID_NOW,
    );
    let overlay = window(
        WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
        w!("FreefallCompanion"),
        "",
        WS_POPUP,
        [0, 0, 360, 32],
        None,
    )?;
    // SAFETY: our own layered window; magenta pixels are transparent.
    unsafe { SetLayeredWindowAttributes(overlay, KEY, 0, LWA_COLORKEY) }.map_err(|e| e.to_string())?;
    let ink = window(
        WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
        w!("FreefallInk"),
        "",
        WS_POPUP,
        virtual_screen(),
        None,
    )?;
    // SAFETY: as the companion.
    unsafe { SetLayeredWindowAttributes(ink, KEY, 0, LWA_COLORKEY) }.map_err(|e| e.to_string())?;

    // Ctrl+Space, or Ctrl+Shift+Space when another program has it (as on a
    // Mac with more than one keyboard layout).
    // SAFETY: a hot key for our own window.
    let talk_keys = if smoke {
        ""
    } else {
        unsafe {
            if RegisterHotKey(Some(main), HOTKEY_TALK, MOD_CONTROL | MOD_NOREPEAT, VK_SPACE.0 as u32).is_ok() {
                "Ctrl+Space"
            } else if RegisterHotKey(
                Some(main),
                HOTKEY_TALK,
                MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT,
                VK_SPACE.0 as u32,
            )
            .is_ok()
            {
                "Ctrl+Shift+Space"
            } else {
                ""
            }
        }
    };
    set_main(main);
    let panel = Panel::new(main, include_str!(concat!(env!("OUT_DIR"), "/panel.html")))?;
    // SAFETY: our own window; the icons live as long as the process.
    unsafe {
        SendMessageW(
            main,
            WM_SETICON,
            Some(WPARAM(ICON_BIG as usize)),
            Some(LPARAM(freefall_icon(32).0 as isize)),
        );
        SendMessageW(
            main,
            WM_SETICON,
            Some(WPARAM(ICON_SMALL as usize)),
            Some(LPARAM(freefall_icon(16).0 as isize)),
        );
    }

    let (to_worker, worker_rx) = mpsc::channel();
    let (to_ui, ui_rx) = mpsc::channel::<ToUi>();
    let main_raw = main.0 as isize;
    let post = move |m: ToUi| {
        if to_ui.send(m).is_ok() {
            // SAFETY: posting to our own window (any thread may post).
            unsafe {
                let _ = PostMessageW(Some(HWND(main_raw as *mut _)), WM_WAKE, WPARAM(0), LPARAM(0));
            }
        }
    };
    let worker_settings = settings.clone();
    let poster: Arc<dyn Fn(ToUi) + Send + Sync> = Arc::new(post.clone());
    let (voice_tx, voice_rx) = mpsc::channel();
    std::thread::spawn(move || speaker(voice_rx));
    let worker_thread = std::thread::spawn(move || worker(worker_rx, post, worker_settings));
    UI.with(|u| {
        *u.borrow_mut() = Some(Ui {
            panel,
            hotkey: talk_keys,
            busy: false,
            recording_since: None,
            recorder: None,
            push_to_talk: false,
            esc_down: false,
            last_esc: None,
            smoke,
            main,
            overlay,
            ink,
            inks: Vec::new(),
            confirm,
            worker: to_worker,
            from_worker: ui_rx,
            settings,
            talking: None,
            front: None,
            voice: voice_tx,
            post: poster,
            pending: None,
            point: None,
        })
    });
    // SAFETY: our icon on our window; the message loop owns the thread.
    unsafe {
        let mut nid = NOTIFYICONDATAW {
            cbSize: size_of::<NOTIFYICONDATAW>() as u32,
            hWnd: main,
            uID: 1,
            uFlags: NIF_ICON | NIF_MESSAGE | NIF_TIP,
            uCallbackMessage: WM_TRAY,
            hIcon: freefall_icon(GetSystemMetrics(SM_CXSMICON)),
            ..Default::default()
        };
        let tip: Vec<u16> = "Freefall".encode_utf16().collect();
        nid.szTip[..tip.len()].copy_from_slice(&tip);
        if smoke {
            eprintln!("smoke starting");
            SetTimer(Some(main), TIMER_SMOKE, 30000, None);
        } else {
            let _ = Shell_NotifyIconW(NIM_ADD, &nid);
            toggle_main(main);
        }
        let mut msg = MSG::default();
        while GetMessageW(&mut msg, None, 0, 0).as_bool() {
            if IsWindowVisible(confirm).as_bool() && IsDialogMessageW(confirm, &msg).as_bool() {
                continue;
            }
            let _ = TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
    }
    // Quit was sent on WM_DESTROY: wait for the worker to stop the brain it started.
    let _ = worker_thread.join();
    let state = UI.with(|u| u.borrow_mut().take());
    drop(state);
    if smoke && !smoke_passed() {
        std::process::exit(2);
    }
    Ok(())
}
