//! The Windows tray app: tray icon, typed Ask, Status, Retry, Stop and Quit,
//! plus the first-run explanation and its offline Demo.
//!
//! This module is the only place that creates windows. The dialogs' content is
//! the React UI in `clients/windows/ui`, hosted in a WebView2 child window
//! (`win::web`): the page draws the Liquid Glass look and posts JSON messages
//! for the actions native controls used to send. The session runs on a worker
//! thread (`agent`), so stopping and quitting stay responsive while a model or
//! capture call is in flight.

use std::cell::RefCell;
use std::ffi::c_void;
use std::path::{Path, PathBuf};
use std::ptr::null_mut;
use std::rc::Rc;
use std::sync::OnceLock;
use std::time::{Duration, Instant};

thread_local! {
    /// Pages that posted `ready` while the tray state was borrowed (the
    /// timer answers them as soon as the borrow is released).
    static PENDING: RefCell<Vec<(Kind, HWND)>> = const { RefCell::new(Vec::new()) };
    /// Tray actions that arrived while the tray state was borrowed (a
    /// dialog's web view being built): handled on the next tick, so a click
    /// or a menu command given while a dialog opens is never lost.
    static DEFERRED: RefCell<Vec<Action>> = const { RefCell::new(Vec::new()) };
}

/// A tray action from a window message: what the tray does for it now.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Action {
    /// WM_SHOW or a click on the tray icon: the onboarding page or Ask.
    Show,
    /// A tray menu item id (WM_COMMAND).
    Command(u32),
}

use freefall_client_core::backend::Backends;
use freefall_client_core::privacy::TargetBinding;
use freefall_client_core::fakes;
use freefall_client_core::plan::PointerSpeed;
use freefall_client_core::protocol::Mode;
use freefall_client_core::safety::UserEvent;
use freefall_client_core::voice::{SpeechJob, SpeechModels};
use windows::Win32::Foundation::{
    CloseHandle, COLORREF, ERROR_ALREADY_EXISTS, GetLastError, HINSTANCE, HWND, LPARAM, LRESULT,
    WPARAM,
};
use windows::Win32::Graphics::Gdi::{CreateRoundRectRgn, CreateSolidBrush, SetWindowRgn};
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::System::Threading::CreateMutexW;
use windows::Win32::UI::HiDpi::GetDpiForSystem;
use windows::Win32::UI::Input::KeyboardAndMouse::{
    HOT_KEY_MODIFIERS, MOD_ALT, MOD_CONTROL, MOD_NOREPEAT, MOD_SHIFT, MOD_WIN, RegisterHotKey,
    UnregisterHotKey,
};
use windows::Win32::UI::Input::KeyboardAndMouse::ReleaseCapture;
use windows::Win32::UI::Shell::{
    NIF_ICON, NIF_MESSAGE, NIF_TIP, NIM_ADD, NIM_DELETE, NIM_MODIFY, NOTIFYICONDATAW,
    Shell_NotifyIconW,
};
use windows::Win32::UI::WindowsAndMessaging::{
    AppendMenuW, CREATESTRUCTW, CreatePopupMenu, CreateWindowExW, DefWindowProcW, DestroyMenu,
    DestroyWindow, DispatchMessageW, FindWindowW, GetCursorPos, GetMessageW, GetSystemMetrics,
    GetWindowLongPtrW, GWLP_USERDATA, HICON, HMENU, IDC_ARROW, IDI_APPLICATION, KillTimer,
    LoadCursorW, LoadIconW, MB_ICONERROR, MB_OK, MENU_ITEM_FLAGS, MF_GRAYED, MF_SEPARATOR,
    MF_STRING, MSG, MessageBoxW, PostMessageW, PostQuitMessage, RegisterClassExW, SM_CXSCREEN,
    SM_CYSCREEN, SW_HIDE, SW_SHOWNORMAL, SendMessageW, SetForegroundWindow, SetTimer,
    SetWindowLongPtrW, ShowWindow, TrackPopupMenuEx, TranslateMessage, TPM_RETURNCMD,
    TPM_RIGHTBUTTON, WINDOW_EX_STYLE, WM_APP, WM_CLOSE, WM_COMMAND, WM_DESTROY,
    WM_HOTKEY, WM_LBUTTONUP, WM_NCCREATE, WM_NCDESTROY, WM_NCLBUTTONDOWN, WM_RBUTTONUP, WM_TIMER,
    WNDCLASSEXW, WNDCLASS_STYLES, WS_EX_DLGMODALFRAME, WS_EX_TOOLWINDOW, WS_OVERLAPPED, WS_POPUP,
    WS_SYSMENU,
};
use windows::core::PCWSTR;

use crate::agent::{Phase, Status, Worker};
use crate::app_notes::{self, Answer};
use crate::tray::{
    self, ASK_TITLE, DEMO_REQUEST, FIRST_RUN_TEXT, FIRST_RUN_TITLE, HISTORY_TITLE, STATUS_TITLE, Settings,
    TRAY_TITLE,
};

const CLASS_NAME: &str = "FreefallWindow";
const TRAY_ICON_ID: u32 = 1;
const TIMER_ID: usize = 1;
const WM_TRAY: u32 = WM_APP + 2;
const WM_SHOW: u32 = WM_APP + 3;

// Menu ids. The E2E test posts WM_COMMAND with these ids to the hidden tray
// window, after proving the Start menu shortcut launches it.
const CMD_ASK: u32 = 1001;
const CMD_STATUS: u32 = 1002;
const CMD_RETRY: u32 = 1003;
const CMD_STOP: u32 = 1004;
const CMD_QUIT: u32 = 1005;
// Set up… again: the onboarding page with the saved choices (a new model,
// decider, keys or tunnel). Continue restarts the brain the app started.
const CMD_SETUP: u32 = 1006;

// Shell notification messages sent as the callback's lParam low word.
const NIN_SELECT: u32 = 0x0400;
const NIN_KEYSELECT: u32 = 0x0401;

static CLASS: OnceLock<Vec<u16>> = OnceLock::new();

fn wide(text: &str) -> Vec<u16> {
    text.encode_utf16().chain(std::iter::once(0)).collect()
}

fn class_name() -> PCWSTR {
    PCWSTR(CLASS.get_or_init(|| wide(CLASS_NAME)).as_ptr())
}

fn pcwstr(text: &[u16]) -> PCWSTR {
    PCWSTR(text.as_ptr())
}

fn shell() -> Result<HINSTANCE, String> {
    let module = unsafe { GetModuleHandleW(None) }.map_err(|e| format!("GetModuleHandleW: {e}"))?;
    Ok(HINSTANCE(module.0))
}

/// Start the tray app. The process stays in the notification area; closing
/// Ask or Status hides only that window. Quit stops our brain child and exits.
pub fn run() -> i32 {
    // One instance per signed-in user. A second launch shows the first
    // instance's Ask window (or its first-run window) instead of starting a
    // second brain.
    let user = std::env::var("USERNAME").unwrap_or_else(|_| "user".into());
    let clean_user: String = user
        .chars()
        .map(|c| if c.is_ascii_alphanumeric() || matches!(c, '-' | '_' | '.') { c } else { '_' })
        .collect();
    let mutex_name = format!(
        "Local\\FreefallTray-{}",
        if clean_user.is_empty() { "user" } else { &clean_user },
    );
    let mutex_w = wide(&mutex_name);
    let mutex = match unsafe { CreateMutexW(None, true, pcwstr(&mutex_w)) } {
        Ok(h) => h,
        Err(e) => {
            fatal("Freefall could not start", &format!("The per-user instance lock failed: {e}"));
            return 1;
        }
    };
    // GetLastError must be read before any other Win32 call.
    let already = unsafe { GetLastError() } == ERROR_ALREADY_EXISTS;
    if already {
        let class_w = wide(CLASS_NAME);
        let title_w = wide(TRAY_TITLE);
        let mut existing = HWND(null_mut());
        for _ in 0..20 {
            if let Ok(h) = unsafe { FindWindowW(pcwstr(&class_w), pcwstr(&title_w)) } {
                existing = h;
                break;
            }
            std::thread::sleep(std::time::Duration::from_millis(100));
        }
        if !existing.0.is_null() {
            let _ = unsafe { PostMessageW(Some(existing), WM_SHOW, WPARAM(0), LPARAM(0)) };
        }
        let _ = unsafe { CloseHandle(mutex) };
        return 0;
    }

    // WebView2 needs the tray thread to be a single-threaded COM apartment.
    if let Err(e) = super::init_ui() {
        let _ = unsafe { CloseHandle(mutex) };
        fatal("Freefall could not start", &e);
        return 1;
    }
    if let Err(e) = register_class() {
        let _ = unsafe { CloseHandle(mutex) };
        fatal("Freefall could not start", &e);
        return 1;
    }
    let result = run_app();
    let _ = unsafe { CloseHandle(mutex) };
    result
}

fn run_app() -> i32 {
    let paths = super::brain::paths();
    let settings = tray::load_settings(&paths.settings);
    let initial = Status::initial(settings.clone());
    let exe = std::env::current_exe().unwrap_or_else(|_| PathBuf::from("freefall-tray.exe"));
    // Keys come from the Windows Credential Manager and reach only the brain
    // this app starts, in its environment.
    let keys = crate::credentials::keys(&settings);
    set_capture(&settings);
    let worker = Worker::start(
        initial,
        settings.clone(),
        keys,
        exe,
        paths.log.clone(),
        backends,
        launch,
        Some(monitor),
        pick_target,
        Some(super::audio::talk_held),
    );
    let app = Rc::new(RefCell::new(TrayApp::new(worker, settings, paths.settings.clone())));
    // A build an update installed counts its launch: two failed brain
    // starts in a row offer to go back to the previous version.
    crate::update::record_launch(
        &crate::update::state_path(&paths.data_dir),
        &TrayApp::current_version(),
    );
    let tray = match app.borrow_mut().create_tray(&app) {
        Ok(h) => h,
        Err(e) => {
            fatal("Freefall could not start", &e);
            return 1;
        }
    };
    let added = app.borrow_mut().add_tray_icon();
    if let Err(e) = added {
        let _ = unsafe { DestroyWindow(tray) };
        fatal("Freefall could not start", &e);
        return 1;
    }
    // The open and stop shortcuts are Windows hotkeys from the start
    // (onboarding included); a conflict is named in the pages.
    app.borrow_mut().apply_hotkeys();
    let started = {
        let mut a = app.borrow_mut();
        let s = a.settings.clone();
        if s.onboarded {
            let keys = crate::credentials::keys(&s);
            a.worker.start_session(s.demo, None, s.clone(), keys);
            None
        } else {
            a.show_onboarding(&app).err()
        }
    };
    if let Some(e) = started {
        quit_app(&app);
        fatal("Freefall could not start", &e);
        return 1;
    }
    unsafe {
        let _ = SetTimer(Some(tray), TIMER_ID, 100, None);
    }

    let mut msg = MSG::default();
    loop {
        let r = unsafe { GetMessageW(&mut msg, None, 0, 0) };
        if r.0 == 0 || r.0 == -1 {
            break;
        }
        unsafe {
            let _ = TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
    }
    // The windows normally shut down through Quit; this also covers WM_QUIT.
    app.borrow_mut().worker.quit();
    let _ = unsafe { KillTimer(Some(tray), TIMER_ID) };
    0
}

fn register_class() -> Result<(), String> {
    let hinstance = shell()?;
    let class = class_name();
    let icon = match unsafe { LoadIconW(None, IDI_APPLICATION) } {
        Ok(i) => i,
        Err(_) => HICON(null_mut()),
    };
    let cursor = match unsafe { LoadCursorW(None, IDC_ARROW) } {
        Ok(c) => c,
        Err(_) => windows::Win32::UI::WindowsAndMessaging::HCURSOR(null_mut()),
    };
    // The dialogs' base colour behind the transparent web view, in the same
    // dark or light tone the page draws, so the first frame does not flash.
    let dark = crate::theme::dark(super::web::system_dark);
    let background = unsafe {
        if dark {
            CreateSolidBrush(COLORREF(0x0030_100B)) // #0B1030
        } else {
            CreateSolidBrush(COLORREF(0x00F9_EEE9)) // #E9EEF9
        }
    };
    let wc = WNDCLASSEXW {
        cbSize: std::mem::size_of::<WNDCLASSEXW>() as u32,
        style: WNDCLASS_STYLES(0x0002_0000), // CS_DROPSHADOW
        lpfnWndProc: Some(wnd_proc),
        cbClsExtra: 0,
        cbWndExtra: 0,
        hInstance: hinstance,
        hIcon: icon,
        hCursor: cursor,
        hbrBackground: background,
        lpszMenuName: PCWSTR(std::ptr::null()),
        lpszClassName: class,
        hIconSm: icon,
    };
    let atom = unsafe { RegisterClassExW(&wc) };
    if atom == 0 {
        return Err("the Freefall window class could not be registered".into());
    }
    Ok(())
}

fn backends(demo: bool, background: bool, web_dom: bool) -> Result<Backends, String> {
    if demo {
        Ok(fakes::backends(None).0)
    } else {
        super::init()?;
        let (target, exclude) = capture_settings();
        super::backends(target, exclude, background, web_dom)
    }
}

/// The bound app instance (Private mode) and excluded apps, as `backends`
/// reads them: set from the settings before a session starts.
static CAPTURE: std::sync::Mutex<(Option<TargetBinding>, Vec<String>)> =
    std::sync::Mutex::new((None, Vec::new()));

fn capture_settings() -> (Option<TargetBinding>, Vec<String>) {
    CAPTURE.lock().map(|g| g.clone()).unwrap_or_default()
}

fn set_capture(settings: &crate::tray::Settings) {
    let name = settings.private_app.trim();
    let target = if name.is_empty() {
        None
    } else {
        crate::win::find_target(name).ok()
    };
    if let Ok(mut g) = CAPTURE.lock() {
        *g = (target, settings.exclude.clone());
    }
}

/// The Private app picker's lookup: the app's topmost visible window.
fn pick_target(name: &str) -> Option<TargetBinding> {
    crate::win::find_target(name).ok()
}

use windows::Win32::UI::WindowsAndMessaging::MF_CHECKED;

const CMD_DISPLAY_BASE: u32 = 1100;
const CMD_APP_BASE: u32 = 1200;
const CMD_LIVE: u32 = 1007;
const CMD_HISTORY: u32 = 1008;
// Check for Updates…: the title follows the update phase. Go back to
// Freefall X… appears when the last update's brain failed twice.
const CMD_UPDATE: u32 = 1009;
const CMD_ROLLBACK: u32 = 1010;
/// The global hotkeys registered for the open and stop shortcuts.
const HOTKEY_OPEN: i32 = 1;
const HOTKEY_STOP: i32 = 2;

fn hotkey_modifiers(k: tray::Shortcut) -> HOT_KEY_MODIFIERS {
    let mut m = MOD_NOREPEAT;
    if k.win {
        m |= MOD_WIN;
    }
    if k.ctrl {
        m |= MOD_CONTROL;
    }
    if k.alt {
        m |= MOD_ALT;
    }
    if k.shift {
        m |= MOD_SHIFT;
    }
    m
}

/// The displays the picker offers: "Display N (W×H)" in points.
fn picker_displays() -> Vec<(u32, String)> {
    super::capture::display_list()
        .into_iter()
        .map(|d| {
            (
                d.id,
                format!("Display {} ({}×{})", d.id, d.width_pt.round(), d.height_pt.round()),
            )
        })
        .collect()
}

/// The running apps the picker offers, topmost first (their executable names).
fn picker_apps() -> Vec<String> {
    crate::winlist::running_apps(&super::probe::windows(), &super::probe::image_path)
        .into_iter()
        .map(|(name, _)| name)
        .take(8)
        .collect()
}

fn launch(cmd: &tray::BrainCommand) -> Result<std::process::Child, String> {
    super::brain::spawn(cmd)
}

fn monitor(talk: crate::tray::Shortcut) -> Result<Box<dyn FnMut() -> Vec<UserEvent>>, String> {
    let m = super::monitor::Monitor::start(Some(talk))?;
    Ok(Box::new(move || m.drain()))
}

fn fatal(title: &str, text: &str) {
    let t = wide(title);
    let x = wide(text);
    unsafe {
        let _ = MessageBoxW(
            None,
            pcwstr(&x),
            pcwstr(&t),
            MB_OK | MB_ICONERROR,
        );
    }
}

fn center_rect(width: i32, height: i32) -> (i32, i32) {
    let sw = unsafe { GetSystemMetrics(SM_CXSCREEN) };
    let sh = unsafe { GetSystemMetrics(SM_CYSCREEN) };
    ((sw - width) / 2, (sh - height) / 2)
}

/// The window sizes in the page's CSS pixels to physical pixels: the windows
/// are per-monitor DPI aware, so a 150% display gets a 1200 px wide dialog
/// with the same 800 px layout inside it.
fn dpi_scale() -> f32 {
    let dpi = unsafe { GetDpiForSystem() };
    if dpi == 0 { 1.0 } else { dpi as f32 / 96.0 }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum Kind {
    Tray,
    Onboarding,
    Ask,
    Status,
    History,
    Update,
}

struct WindowState {
    kind: Kind,
    app: Rc<RefCell<TrayApp>>,
}

fn state(hwnd: HWND) -> Option<&'static WindowState> {
    let p = unsafe { GetWindowLongPtrW(hwnd, GWLP_USERDATA) } as *const WindowState;
    if p.is_null() { None } else { Some(unsafe { &*p }) }
}

struct TrayApp {
    worker: Worker,
    status: Status,
    settings: Settings,
    settings_path: PathBuf,
    hinstance: HINSTANCE,
    icon: HICON,
    tray: Option<HWND>,
    onboarding: Option<HWND>,
    ask: Option<HWND>,
    status_window: Option<HWND>,
    history: Option<HWND>,
    /// The registered global hotkeys (open the Ask window, stop) and why
    /// one could not be registered (another app already holds it).
    open_hotkey: bool,
    stop_hotkey: bool,
    open_note: Option<String>,
    shortcut_note: Option<String>,
    /// The memory snapshot the setup page last got (never re-sent unchanged).
    memory_posted: Option<(bool, Vec<String>, Vec<String>)>,
    /// The on-device speech models on disk, downloading or removing.
    speech: SpeechModels,
    /// The output lines of the removal in flight (`speech-model remove`).
    speech_remove_output: Vec<String>,
    /// The last speech state posted to the onboarding page.
    speech_posted: Option<serde_json::Value>,
    /// The built-in updater: its phase (the tray menu's title follows it).
    update: crate::update::Phase,
    /// The explicit prompt window (Kind::Update) and the prompt it shows.
    update_prompt: Option<crate::update::Prompt>,
    update_window: Option<HWND>,
    /// What started the check or download in flight (a click or the daily check).
    update_trigger: crate::update::Trigger,
    /// Where "Release notes" and "View releases" open, from the last answer.
    update_notes_url: Option<String>,
    update_releases_url: Option<String>,
    /// The line the Ask page shows when the daily check found a release.
    update_note: Option<String>,
    /// The hourly daily-check tick and the app's start (its first tick 30 s on).
    update_started: Instant,
    update_tick: Instant,
    icon_added: bool,
    quitting: bool,
}

impl TrayApp {
    fn new(worker: Worker, settings: Settings, settings_path: PathBuf) -> Self {
        let hinstance = match shell() {
            Ok(h) => h,
            Err(_) => HINSTANCE(null_mut()),
        };
        let icon = match unsafe { LoadIconW(None, IDI_APPLICATION) } {
            Ok(i) => i,
            Err(_) => HICON(null_mut()),
        };
        TrayApp {
            worker,
            status: Status::initial(settings.clone()),
            settings,
            settings_path,
            hinstance,
            icon,
            tray: None,
            onboarding: None,
            ask: None,
            status_window: None,
            history: None,
            open_hotkey: false,
            stop_hotkey: false,
            open_note: None,
            shortcut_note: None,
            memory_posted: None,
            speech: SpeechModels::default(),
            speech_remove_output: Vec::new(),
            speech_posted: None,
            update: crate::update::Phase::Idle,
            update_prompt: None,
            update_window: None,
            update_trigger: crate::update::Trigger::Daily,
            update_notes_url: None,
            update_releases_url: None,
            update_note: None,
            update_started: Instant::now(),
            // The first daily-check tick is 30 s after the launch.
            update_tick: Instant::now() - Duration::from_secs(3600),
            icon_added: false,
            quitting: false,
        }
    }

    fn create_tray(&mut self, app: &Rc<RefCell<TrayApp>>) -> Result<HWND, String> {
        let hwnd = create_window_for(
            Kind::Tray,
            TRAY_TITLE,
            0,
            0,
            self.hinstance,
            app.clone(),
        )?;
        self.tray = Some(hwnd);
        Ok(hwnd)
    }

    fn add_tray_icon(&mut self) -> Result<(), String> {
        let Some(tray) = self.tray else {
            return Err("the tray window was not created".into());
        };
        let mut nid = NOTIFYICONDATAW {
            cbSize: std::mem::size_of::<NOTIFYICONDATAW>() as u32,
            hWnd: tray,
            uID: TRAY_ICON_ID,
            uFlags: NIF_MESSAGE | NIF_ICON | NIF_TIP,
            uCallbackMessage: WM_TRAY,
            hIcon: self.icon,
            ..Default::default()
        };
        copy_tip(&mut nid.szTip, &self.status.tray_tip());
        if !unsafe { Shell_NotifyIconW(NIM_ADD, &nid) }.as_bool() {
            return Err("the notification-area icon could not be added".into());
        }
        self.icon_added = true;
        Ok(())
    }

    fn update_tip(&mut self) {
        let Some(tray) = self.tray else { return };
        if !self.icon_added {
            return;
        }
        let mut nid = NOTIFYICONDATAW {
            cbSize: std::mem::size_of::<NOTIFYICONDATAW>() as u32,
            hWnd: tray,
            uID: TRAY_ICON_ID,
            uFlags: NIF_TIP,
            ..Default::default()
        };
        copy_tip(&mut nid.szTip, &self.status.tray_tip());
        if !unsafe { Shell_NotifyIconW(NIM_MODIFY, &nid) }.as_bool() {
            // Explorer may have restarted: put the icon back.
            nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP;
            nid.uCallbackMessage = WM_TRAY;
            nid.hIcon = self.icon;
            let _ = unsafe { Shell_NotifyIconW(NIM_ADD, &nid) };
        }
    }

    fn remove_tray_icon(&mut self) {
        let Some(tray) = self.tray.take() else { return };
        if self.icon_added {
            let nid = NOTIFYICONDATAW {
                cbSize: std::mem::size_of::<NOTIFYICONDATAW>() as u32,
                hWnd: tray,
                uID: TRAY_ICON_ID,
                ..Default::default()
            };
            let _ = unsafe { Shell_NotifyIconW(NIM_DELETE, &nid) };
            self.icon_added = false;
        }
    }

    fn poll(&mut self, app: &Rc<RefCell<TrayApp>>) {
        super::web::reap();
        if let Some((key, result)) = super::diagnose::take()
            && let Some(hwnd) = self.onboarding
        {
            super::web::checks(hwnd, &key, &result);
        }
        self.sync_speech();
        self.sync_notes();
        self.sync_update(app);
        let ready: Vec<(Kind, HWND)> = PENDING.with(|p| p.borrow_mut().drain(..).collect());
        for (kind, hwnd) in ready {
            send_state(self, kind, hwnd);
        }
        while let Ok(s) = self.worker.statuses().try_recv() {
            if s == self.status {
                continue;
            }
            let before = self.status.phase;
            self.status = s;
            self.update_tip();
            self.refresh_windows();
            // A brain that fails to start after an update counts towards the
            // rollback; one that starts confirms the update. Every status is
            // read in order, so a fast failure still shows its transition.
            if before == Phase::Starting {
                match self.status.phase {
                    Phase::Ready | Phase::Running => self.brain_health(true, app),
                    Phase::Error => self.brain_health(false, app),
                    _ => {}
                }
            }
        }
        // The clicks and menu commands that arrived while the tray was busy:
        // the borrow that held them off is gone now.
        let deferred: Vec<Action> = DEFERRED.with(|d| d.borrow_mut().drain(..).collect());
        for action in deferred {
            match action {
                Action::Show => {
                    if let Some(h) = self.onboarding {
                        present(h);
                    } else {
                        let _ = self.show_ask(app);
                    }
                }
                Action::Command(id) => self.command(app, id),
            }
        }
    }

    /// A tray menu item: what it does now. Also run from the next poll when
    /// the id arrived while the tray was busy (a dialog opening).
    fn command(&mut self, app: &Rc<RefCell<TrayApp>>, id: u32) {
        match id {
            CMD_ASK => {
                let _ = self.show_ask(app);
            }
            CMD_STATUS => {
                let _ = self.show_status(app);
            }
            CMD_HISTORY => {
                let _ = self.show_history(app);
            }
            CMD_SETUP => {
                let _ = self.show_onboarding(app);
            }
            CMD_UPDATE => self.update_menu_action(app),
            CMD_ROLLBACK => self.ask_to_rollback(app),
            CMD_RETRY => self.worker.retry(),
            CMD_STOP => self.worker.stop_task(),
            CMD_LIVE => self.worker.live(!self.status.live),
            id if (CMD_DISPLAY_BASE..CMD_DISPLAY_BASE + 64).contains(&id) => {
                let _ = self.pick_scope(Some(id - CMD_DISPLAY_BASE), None);
            }
            id if (CMD_APP_BASE..CMD_APP_BASE + 16).contains(&id) => {
                if let Some(name) = picker_apps().get((id - CMD_APP_BASE) as usize).cloned() {
                    let _ = self.pick_scope(None, Some(name));
                }
            }
            _ => {}
        }
    }

    /// Post the notes answer when the background command ends. A command
    /// that could not start reads as "did not answer".
    fn sync_notes(&mut self) {
        if let Some(out) = super::notesmodel::poll() {
            let answer = app_notes::parse(&out).unwrap_or_else(|| Answer::failed("The notes command did not answer."));
            if let Some(h) = self.onboarding {
                super::web::notes(h, &answer);
            }
        }
    }

    /// Register the open and stop shortcuts as Windows hotkeys (press
    /// actions); a shortcut another app already holds is named in Set up…
    /// and in the Ask window instead of failing silently.
    fn apply_hotkeys(&mut self) {
        let Some(tray) = self.tray else {
            return;
        };
        if self.open_hotkey {
            let _ = unsafe { UnregisterHotKey(Some(tray), HOTKEY_OPEN) };
            self.open_hotkey = false;
        }
        if self.stop_hotkey {
            let _ = unsafe { UnregisterHotKey(Some(tray), HOTKEY_STOP) };
            self.stop_hotkey = false;
        }
        self.open_note = None;
        self.shortcut_note = None;
        if let Some(k) = self.settings.open_key {
            let ok = unsafe { RegisterHotKey(Some(tray), HOTKEY_OPEN, hotkey_modifiers(k), k.main_vk()) }.is_ok();
            if ok {
                self.open_hotkey = true;
            } else {
                self.open_note = Some(format!("{} is already used by another app. Pick another shortcut.", k.label()));
            }
        }
        if let Some(k) = self.settings.stop_key {
            let ok = unsafe { RegisterHotKey(Some(tray), HOTKEY_STOP, hotkey_modifiers(k), k.main_vk()) }.is_ok();
            if ok {
                self.stop_hotkey = true;
            } else {
                self.shortcut_note = Some(format!("{} is already used by another app. Pick another shortcut.", k.label()));
            }
        }
        for h in [self.onboarding, self.ask].into_iter().flatten() {
            super::web::shortcut_notes(h, self.open_note.as_deref(), self.shortcut_note.as_deref());
        }
    }

    /// The background speech-model command's new lines and end: the state
    /// machine keeps what is on disk, the download progress or the removal
    /// error, and the onboarding page gets the new snapshot.
    fn sync_speech(&mut self) {
        let mut changed = false;
        let mut installed: Option<String> = None;
        while let Some((job, lines, done)) = super::speechmodel::poll() {
            match job {
                SpeechJob::Status => {
                    if let Some(ok) = done {
                        self.speech.end_status(ok, &lines);
                    } else {
                        for line in &lines {
                            self.speech.apply_status_line(line);
                        }
                    }
                    changed = true;
                }
                SpeechJob::Install(_) => {
                    for line in &lines {
                        self.speech.install_line(line);
                    }
                    if done.is_some() {
                        installed = self.speech.end_install();
                        changed = true;
                    } else if !lines.is_empty() {
                        changed = true;
                    }
                }
                SpeechJob::Remove(_) => {
                    self.speech_remove_output.extend(lines);
                    if let Some(ok) = done {
                        let output = std::mem::take(&mut self.speech_remove_output);
                        let failed = self.speech.end_remove(ok, &output).is_some();
                        changed = true;
                        if failed && !super::speechmodel::running() {
                            // Files may remain on disk: read the real state.
                            self.start_speech_job(SpeechJob::Status);
                        }
                    }
                }
            }
        }
        if changed
            && let Some(hwnd) = self.onboarding
        {
            let snapshot = self.speech.snapshot_json();
            if self.speech_posted.as_ref() != Some(&snapshot) || installed.is_some() {
                super::web::speech(hwnd, &self.speech, installed.as_deref());
                self.speech_posted = Some(snapshot);
            }
        }
    }

    /// Start one `speech-model` command in the background: check, download
    /// or remove. One runs at a time; the page gets the new state.
    fn start_speech_job(&mut self, job: SpeechJob) {
        if super::speechmodel::running() {
            return;
        }
        let exe = std::env::current_exe().unwrap_or_else(|_| PathBuf::from("freefall-tray.exe"));
        let fallback = std::env::var_os("FREEFALL_WINDOWS_PYTHON")
            .or_else(|| std::env::var_os("FREEFALL_PYTHON"))
            .map(PathBuf::from);
        let (action, model) = match &job {
            SpeechJob::Status => ("status", None),
            SpeechJob::Install(id) => ("install", Some(id.as_str())),
            SpeechJob::Remove(id) => ("remove", Some(id.as_str())),
        };
        let built = match tray::speech_model_command(&exe, fallback, action, model) {
            Ok(c) => c,
            Err(_) => {
                // The bundled brain is missing: on-device models cannot be
                // checked, downloaded or removed.
                match &job {
                    SpeechJob::Status => self.speech.end_status(false, &[]),
                    SpeechJob::Install(_) => {
                        let _ = self.speech.end_install();
                    }
                    SpeechJob::Remove(_) => {
                        let _ = self.speech.end_remove(false, &[]);
                    }
                }
                if let Some(hwnd) = self.onboarding {
                    super::web::speech(hwnd, &self.speech, None);
                }
                return;
            }
        };
        let (program, args) = built;
        match &job {
            SpeechJob::Status => self.speech.begin_status(),
            SpeechJob::Install(id) => {
                if !self.speech.begin_install(id) {
                    return;
                }
            }
            SpeechJob::Remove(id) => {
                if !self.speech.begin_remove(id) {
                    return;
                }
                self.speech_remove_output.clear();
            }
        }
        if !super::speechmodel::start(job.clone(), &program, &args) {
            match &job {
                SpeechJob::Status => {}
                SpeechJob::Install(_) => {
                    let _ = self.speech.end_install();
                }
                SpeechJob::Remove(_) => {
                    let _ = self.speech.end_remove(false, &[]);
                }
            }
        }
        if let Some(hwnd) = self.onboarding {
            super::web::speech(hwnd, &self.speech, None);
            self.speech_posted = Some(self.speech.snapshot_json());
        }
    }

    /// Post the current status to the open Ask and Status pages (the page
    /// draws the status pill, the summary panel, the active steps and
    /// Recent), the history to the History window, and the memory to the
    /// setup page when it changed.
    fn refresh_windows(&mut self) {
        for h in [self.ask, self.status_window].into_iter().flatten() {
            super::web::status(h, &self.status);
            super::web::shortcut_notes(h, self.open_note.as_deref(), self.shortcut_note.as_deref());
        }
        if let Some(h) = self.history {
            super::web::history(h, &self.status);
        }
        if let Some(h) = self.onboarding {
            let snap = (
                self.status.memory_on,
                self.status.memory_tasks.clone(),
                self.status.memory_preferences.clone(),
            );
            if self.memory_posted.as_ref() != Some(&snap) {
                self.memory_posted = Some(snap);
                super::web::memory(h, &self.status);
            }
        }
    }

    /// The profile folder (`%LOCALAPPDATA%\Freefall`): the settings, the
    /// update state, the kept previous MSI and the download folder live there.
    fn profile(&self) -> PathBuf {
        self.settings_path
            .parent()
            .map(Path::to_path_buf)
            .unwrap_or_default()
    }

    fn tray_exe() -> PathBuf {
        std::env::current_exe().unwrap_or_else(|_| PathBuf::from("freefall-tray.exe"))
    }

    /// The installed version: Windows Installer's DisplayVersion for the
    /// Freefall product (the MSI's ProductVersion), or this build's own
    /// version when it was not installed from an MSI.
    fn current_version() -> String {
        super::update::installed_product()
            .map(|p| p.version)
            .unwrap_or_else(|| crate::update::VERSION.to_string())
    }

    fn python_fallback() -> Option<PathBuf> {
        std::env::var_os("FREEFALL_WINDOWS_PYTHON")
            .or_else(|| std::env::var_os("FREEFALL_PYTHON"))
            .map(PathBuf::from)
    }

    /// Show one explicit update prompt (the prompt window) and keep it for
    /// the page to ask for when it loads.
    fn show_update_prompt(
        &mut self,
        app: &Rc<RefCell<TrayApp>>,
        prompt: crate::update::Prompt,
    ) -> Result<(), String> {
        if let Some(h) = self.update_window {
            self.update_prompt = Some(prompt);
            if let Some(p) = &self.update_prompt {
                super::web::update_prompt(h, p);
            }
            present(h);
            return Ok(());
        }
        let hwnd = create_window_for(
            Kind::Update,
            crate::update::PROMPT_TITLE,
            800,
            360,
            self.hinstance,
            app.clone(),
        )?;
        self.update_window = Some(hwnd);
        self.update_prompt = Some(prompt);
        present(hwnd);
        Ok(())
    }

    fn close_update_prompt(&mut self) {
        self.update_prompt = None;
        if let Some(h) = self.update_window.take() {
            // Drop the page's web view even when this runs inside its own
            // message (the timer reaps the dropped view).
            super::web::close(h);
            let _ = unsafe { DestroyWindow(h) };
        }
    }

    fn set_update_note(&mut self, note: Option<String>) {
        if self.update_note == note {
            return;
        }
        self.update_note = note.clone();
        if let Some(h) = self.ask {
            super::web::update_note(h, note.as_deref());
        }
    }

    /// The hourly daily-check tick: a check 30 s after the launch and then
    /// at most once a day while the opt-in is on (never while a check runs).
    fn update_daily_tick(&mut self, app: &Rc<RefCell<TrayApp>>) {
        if self.update_started.elapsed() < Duration::from_secs(30) {
            return;
        }
        if self.update_tick.elapsed() < Duration::from_secs(3600) {
            return;
        }
        self.update_tick = Instant::now();
        if !self.settings.onboarded || !matches!(self.update, crate::update::Phase::Idle) {
            return;
        }
        let last = (self.settings.update_last_check > 0).then_some(self.settings.update_last_check);
        if crate::update::should_check(
            crate::update::Trigger::Daily,
            self.settings.update_daily,
            last,
            crate::update::now_secs(),
        ) {
            self.start_check(app, crate::update::Trigger::Daily);
        }
    }

    /// The update command's end and the download progress: the answer is
    /// read, the next prompt shown (the daily check only tells) and the
    /// menu follows the phase.
    fn sync_update(&mut self, app: &Rc<RefCell<TrayApp>>) {
        if let Some(done) = super::update::poll() {
            match done.job {
                super::update::Job::Check => self.finish_check(app, done),
                super::update::Job::Download => self.finish_download(app, done),
            }
        }
        if let crate::update::Phase::Downloading { offer, percent } = self.update.clone()
            && let Some((done, total)) = super::update::peek_progress()
        {
            let p = crate::update::percent(done, total);
            if p != percent {
                self.update = crate::update::Phase::Downloading {
                    offer,
                    percent: p,
                };
            }
        }
        self.update_daily_tick(app);
    }

    /// Ask GitHub once (in the brain) for a newer signed release: only
    /// when the user clicks "Check for Updates…", or the opt-in daily check
    /// is on and a day passed since the last one.
    fn start_check(&mut self, app: &Rc<RefCell<TrayApp>>, trigger: crate::update::Trigger) {
        if !matches!(self.update, crate::update::Phase::Idle) {
            return;
        }
        let last = (self.settings.update_last_check > 0).then_some(self.settings.update_last_check);
        if !crate::update::should_check(
            trigger,
            self.settings.update_daily,
            last,
            crate::update::now_secs(),
        ) {
            return;
        }
        let exe = Self::tray_exe();
        let current = Self::current_version();
        let built = tray::update_command(&exe, Self::python_fallback(), &current, None);
        let (program, args) = match built {
            Ok(c) => c,
            Err(e) => {
                if trigger == crate::update::Trigger::User {
                    let prompt = crate::update::fail_prompt(&e, None);
                    let _ = self.show_update_prompt(app, prompt);
                }
                return;
            }
        };
        self.update_trigger = trigger;
        self.update = crate::update::Phase::Checking;
        if !super::update::start(super::update::Job::Check, &program, &args) {
            self.update = crate::update::Phase::Idle;
        }
    }

    fn finish_check(&mut self, app: &Rc<RefCell<TrayApp>>, done: super::update::Finished) {
        let trigger = self.update_trigger;
        self.update = crate::update::Phase::Idle;
        // The check happened: the daily one waits a day from now.
        let now = crate::update::now_secs();
        if self.settings.update_last_check != now {
            self.settings.update_last_check = now;
            let _ = tray::save_settings(&self.settings_path, &self.settings);
        }
        let outcome = if done.timed_out {
            crate::update::Outcome::Failed(
                "The update check did not finish. Try again later.".into(),
                self.update_releases_url.clone(),
            )
        } else {
            crate::update::parse_outcome(&done.output, &Self::current_version())
        };
        self.handle_check_outcome(app, outcome, trigger);
    }

    fn handle_check_outcome(
        &mut self,
        app: &Rc<RefCell<TrayApp>>,
        outcome: crate::update::Outcome,
        trigger: crate::update::Trigger,
    ) {
        match &outcome {
            crate::update::Outcome::Available(o) | crate::update::Outcome::Downloaded(o) => {
                self.update_notes_url = o.notes_url.clone();
                self.update_releases_url = o.releases_url.clone();
            }
            crate::update::Outcome::NoKey(_, releases)
            | crate::update::Outcome::Failed(_, releases)
                if releases.is_some() =>
            {
                self.update_releases_url = releases.clone();
            }
            _ => {}
        }
        match crate::update::next(&outcome, trigger) {
            crate::update::Next::AskToDownload => {
                if let crate::update::Outcome::Available(o) = outcome {
                    self.update = crate::update::Phase::Available(o.clone());
                    self.ask_to_download(app, &o);
                }
            }
            crate::update::Next::NotifyOnly => {
                if let crate::update::Outcome::Available(o) = outcome {
                    self.update = crate::update::Phase::Available(o.clone());
                    self.set_update_note(Some(crate::update::notice_line(&o)));
                }
            }
            crate::update::Next::TellUser(words) => {
                let prompt = match &outcome {
                    crate::update::Outcome::NoKey(_, releases) => {
                        crate::update::tell_prompt(&words, releases.as_deref())
                    }
                    crate::update::Outcome::Failed(_, releases) => {
                        crate::update::fail_prompt(&words, releases.as_deref())
                    }
                    _ => crate::update::tell_prompt(&words, None),
                };
                let _ = self.show_update_prompt(app, prompt);
            }
            crate::update::Next::StayQuiet => {}
        }
    }

    /// "Freefall X is available (you have Y). Download?": the click on
    /// Download is the user's first confirmation.
    fn ask_to_download(&mut self, app: &Rc<RefCell<TrayApp>>, offer: &crate::update::Offer) {
        self.set_update_note(None);
        let prompt = crate::update::download_prompt(offer);
        let _ = self.show_update_prompt(app, prompt);
    }

    /// The verified MSI is on disk: check its Authenticode signature
    /// against the running build and the signed manifest, then ask "Ready.
    /// Restart and install?" (the second confirmation).
    fn finish_download(&mut self, app: &Rc<RefCell<TrayApp>>, done: super::update::Finished) {
        let crate::update::Phase::Downloading { offer, .. } = self.update.clone() else {
            self.update = crate::update::Phase::Idle;
            return;
        };
        if done.timed_out {
            self.update = crate::update::Phase::Idle;
            let prompt = crate::update::fail_prompt(
                "The download did not finish. Try again later.",
                offer.releases_url.as_deref(),
            );
            let _ = self.show_update_prompt(app, prompt);
            return;
        }
        match crate::update::parse_outcome(&done.output, &Self::current_version()) {
            crate::update::Outcome::Downloaded(got) => {
                let path = got.path.clone().unwrap_or_default();
                let candidate = super::update::signature_of(Path::new(&path));
                let running = super::update::signature_of(&Self::tray_exe());
                match crate::update::trust(&running, &candidate, got.asset.publisher.as_deref()) {
                    crate::update::Trust::Accept { note } => {
                        self.update_notes_url = got.notes_url.clone();
                        self.update_releases_url = got.releases_url.clone();
                        self.update = crate::update::Phase::Ready {
                            offer: got.clone(),
                            msi: path,
                            note: note.clone(),
                        };
                        let prompt = crate::update::restart_prompt(&got, note.as_deref());
                        let _ = self.show_update_prompt(app, prompt);
                    }
                    crate::update::Trust::Refuse(why) => {
                        let _ = std::fs::remove_file(&path);
                        self.update = crate::update::Phase::Idle;
                        let prompt = crate::update::fail_prompt(&why, got.releases_url.as_deref());
                        let _ = self.show_update_prompt(app, prompt);
                    }
                }
            }
            other => {
                let why = match other {
                    crate::update::Outcome::Failed(m, _) => m,
                    _ => crate::update::UNREADABLE.into(),
                };
                self.update = crate::update::Phase::Idle;
                let prompt = crate::update::fail_prompt(&why, offer.releases_url.as_deref());
                let _ = self.show_update_prompt(app, prompt);
            }
        }
    }

    /// What the update menu item does next, as the Mac's menu item does:
    /// idle checks, an offer asks to download, a verified download asks to
    /// restart.
    fn update_menu_action(&mut self, app: &Rc<RefCell<TrayApp>>) {
        match self.update.clone() {
            crate::update::Phase::Idle => self.start_check(app, crate::update::Trigger::User),
            crate::update::Phase::Available(o) => self.ask_to_download(app, &o),
            crate::update::Phase::Ready { offer, note, .. } => {
                let prompt = crate::update::restart_prompt(&offer, note.as_deref());
                let _ = self.show_update_prompt(app, prompt);
            }
            _ => {}
        }
    }

    /// "Go back to Freefall X…": the prompt asks first.
    fn ask_to_rollback(&mut self, app: &Rc<RefCell<TrayApp>>) {
        let profile = self.profile();
        let Some(old) = crate::update::rollback_version(&crate::update::state_path(&profile)) else {
            return;
        };
        let prompt = crate::update::rollback_prompt(&Self::current_version(), &old);
        let _ = self.show_update_prompt(app, prompt);
    }

    /// A prompt button: what it does is fixed by the prompt's action.
    /// Returns true when the app must quit (the install helper installs
    /// once this process is gone).
    fn update_action(
        &mut self,
        app: &Rc<RefCell<TrayApp>>,
        action: crate::update::PromptAction,
    ) -> bool {
        use crate::update::{InstallGate, PromptAction};
        match action {
            PromptAction::Download => {
                self.close_update_prompt();
                if let crate::update::Phase::Available(o) = self.update.clone() {
                    self.start_download(app, &o);
                }
            }
            PromptAction::Later | PromptAction::Ok | PromptAction::Keep => {
                self.close_update_prompt();
            }
            PromptAction::ReleaseNotes => {
                let url = self.update_notes_url.clone();
                self.close_update_prompt();
                if let Some(u) = url {
                    super::update::open_url(&u);
                }
            }
            PromptAction::ViewReleases => {
                let url = self.update_releases_url.clone();
                self.close_update_prompt();
                if let Some(u) = url {
                    super::update::open_url(&u);
                }
            }
            PromptAction::Restart => {
                match crate::update::install_gate(self.status.phase == Phase::Running) {
                    // The prompt says why in place, in the same window: the
                    // user's task is still running.
                    InstallGate::WaitForTask(why) => {
                        let prompt = crate::update::tell_prompt(why, None);
                        let _ = self.show_update_prompt(app, prompt);
                    }
                    InstallGate::Ready => {
                        self.close_update_prompt();
                        return self.install_update(app);
                    }
                }
            }
            PromptAction::Rollback => {
                match crate::update::install_gate(self.status.phase == Phase::Running) {
                    InstallGate::WaitForTask(why) => {
                        let prompt = crate::update::tell_prompt(why, None);
                        let _ = self.show_update_prompt(app, prompt);
                    }
                    InstallGate::Ready => {
                        self.close_update_prompt();
                        return self.rollback_update(app);
                    }
                }
            }
        }
        false
    }

    /// The Ask page's update note: "Download…" asks the download prompt
    /// for the offered release, "Later" hides the line.
    fn update_note_action(&mut self, app: &Rc<RefCell<TrayApp>>, action: &str) {
        match action {
            "download" => {
                self.set_update_note(None);
                match self.update.clone() {
                    crate::update::Phase::Available(o) => self.ask_to_download(app, &o),
                    crate::update::Phase::Idle => self.start_check(app, crate::update::Trigger::User),
                    _ => {}
                }
            }
            "later" => self.set_update_note(None),
            _ => {}
        }
    }

    fn start_download(&mut self, app: &Rc<RefCell<TrayApp>>, offer: &crate::update::Offer) {
        let profile = self.profile();
        let dir = crate::update::updates_dir(&profile).display().to_string();
        let exe = Self::tray_exe();
        let current = Self::current_version();
        let built = tray::update_command(&exe, Self::python_fallback(), &current, Some(&dir));
        let (program, args) = match built {
            Ok(c) => c,
            Err(e) => {
                self.update = crate::update::Phase::Idle;
                let prompt = crate::update::fail_prompt(&e, offer.releases_url.as_deref());
                let _ = self.show_update_prompt(app, prompt);
                return;
            }
        };
        self.update_releases_url = offer.releases_url.clone();
        self.update_notes_url = offer.notes_url.clone();
        self.update = crate::update::Phase::Downloading {
            offer: offer.clone(),
            percent: 0,
        };
        if !super::update::start(super::update::Job::Download, &program, &args) {
            self.update = crate::update::Phase::Available(offer.clone());
        }
    }

    /// Stop what the worker and the background commands were doing before
    /// the helper quits this app: the brain child, a notes or speech model
    /// command and a running updater command.
    fn stop_for_install(&mut self) {
        super::speechmodel::cancel();
        super::notesmodel::cancel();
        super::update::cancel();
        self.worker.quit();
    }

    /// The user accepted "Restart": keep the installed product's cached MSI
    /// (the rollback goes back to it), write the update state, then quit
    /// and let the helper run msiexec and start the installed app again.
    fn install_update(&mut self, app: &Rc<RefCell<TrayApp>>) -> bool {
        let crate::update::Phase::Ready { offer, msi, .. } = self.update.clone() else {
            return false;
        };
        // Check again right before the swap: the downloaded file sat on disk.
        let candidate = super::update::signature_of(Path::new(&msi));
        let running = super::update::signature_of(&Self::tray_exe());
        if let crate::update::Trust::Refuse(why) =
            crate::update::trust(&running, &candidate, offer.asset.publisher.as_deref())
        {
            let _ = std::fs::remove_file(&msi);
            self.update = crate::update::Phase::Idle;
            let prompt = crate::update::fail_prompt(&why, offer.releases_url.as_deref());
            let _ = self.show_update_prompt(app, prompt);
            return false;
        }
        let profile = self.profile();
        let Some(installed) = super::update::installed_product() else {
            self.update = crate::update::Phase::Idle;
            let prompt = crate::update::fail_prompt(
                "The installed Freefall package was not found, so the update was not installed.",
                offer.releases_url.as_deref(),
            );
            let _ = self.show_update_prompt(app, prompt);
            return false;
        };
        let previous = crate::update::previous_msi(&profile);
        if let Err(e) = std::fs::copy(&installed.local_package, &previous) {
            self.update = crate::update::Phase::Idle;
            let prompt = crate::update::fail_prompt(
                &format!(
                    "The previous version's installer could not be kept ({e}), so the update was not installed."
                ),
                offer.releases_url.as_deref(),
            );
            let _ = self.show_update_prompt(app, prompt);
            return false;
        }
        let state = crate::update::State {
            from_version: installed.version.clone(),
            to_version: offer.version.clone(),
            previous_msi: previous.display().to_string(),
            launches: 0,
            brain_failures: 0,
            healthy: false,
        };
        if let Err(e) = crate::update::save_state(&crate::update::state_path(&profile), &state) {
            self.update = crate::update::Phase::Idle;
            let prompt = crate::update::fail_prompt(&e, offer.releases_url.as_deref());
            let _ = self.show_update_prompt(app, prompt);
            return false;
        }
        self.update = crate::update::Phase::Installing;
        self.stop_for_install();
        let exe = Self::tray_exe();
        let cleanup = [PathBuf::from(&msi)];
        match super::update::spawn_helper(
            &profile,
            std::process::id(),
            Some(Path::new(&msi)),
            None,
            &exe,
            &cleanup,
        ) {
            Ok(()) => true,
            Err(e) => {
                self.update = crate::update::Phase::Ready {
                    offer,
                    msi,
                    note: None,
                };
                let prompt = crate::update::fail_prompt(&e, None);
                let _ = self.show_update_prompt(app, prompt);
                false
            }
        }
    }

    /// The user accepted "Go back to Freefall X": uninstall the newer
    /// product and install the kept previous MSI in its place through the
    /// helper, then clear the state.
    fn rollback_update(&mut self, app: &Rc<RefCell<TrayApp>>) -> bool {
        let profile = self.profile();
        let state_path = crate::update::state_path(&profile);
        let Some(state) = crate::update::load_state(&state_path) else {
            return false;
        };
        if crate::update::rollback_version(&state_path).is_none() {
            return false;
        }
        let previous = PathBuf::from(&state.previous_msi);
        let Some(code) = super::update::installed_product_code() else {
            let prompt = crate::update::fail_prompt(
                "The installed Freefall package was not found, so nothing was rolled back.",
                None,
            );
            let _ = self.show_update_prompt(app, prompt);
            return false;
        };
        self.update = crate::update::Phase::Installing;
        self.stop_for_install();
        let exe = Self::tray_exe();
        let cleanup = [previous.clone(), state_path.clone()];
        match super::update::spawn_helper(
            &profile,
            std::process::id(),
            Some(&previous),
            Some(Path::new(&code)),
            &exe,
            &cleanup,
        ) {
            Ok(()) => true,
            Err(e) => {
                self.update = crate::update::Phase::Idle;
                let prompt = crate::update::fail_prompt(&e, None);
                let _ = self.show_update_prompt(app, prompt);
                false
            }
        }
    }

    /// The brain's health after an update: two failed starts in a row ask
    /// "Go back to Freefall X?". Builds that were not just installed are
    /// left alone.
    fn brain_health(&mut self, ok: bool, app: &Rc<RefCell<TrayApp>>) {
        let profile = self.profile();
        let health = crate::update::record_brain(
            &crate::update::state_path(&profile),
            ok,
            &Self::current_version(),
        );
        if let crate::update::Health::OfferRollback(to) = health {
            let prompt = crate::update::rollback_prompt(&Self::current_version(), &to);
            let _ = self.show_update_prompt(app, prompt);
        }
    }

    fn show_onboarding(&mut self, app: &Rc<RefCell<TrayApp>>) -> Result<(), String> {
        if let Some(h) = self.onboarding {
            present(h);
            return Ok(());
        }
        let hwnd = create_window_for(
            Kind::Onboarding,
            FIRST_RUN_TITLE,
            800,
            760,
            self.hinstance,
            app.clone(),
        )?;
        self.onboarding = Some(hwnd);
        present(hwnd);
        // Read what speech models are on disk (or being removed).
        self.start_speech_job(SpeechJob::Status);
        Ok(())
    }

    fn show_ask(&mut self, app: &Rc<RefCell<TrayApp>>) -> Result<(), String> {
        if let Some(h) = self.onboarding {
            present(h);
            return Ok(());
        }
        if let Some(h) = self.ask {
            self.refresh_windows();
            present(h);
            super::web::focus_input(h);
            return Ok(());
        }
        let hwnd = create_window_for(
            Kind::Ask,
            ASK_TITLE,
            800,
            620,
            self.hinstance,
            app.clone(),
        )?;
        self.ask = Some(hwnd);
        self.refresh_windows();
        present(hwnd);
        super::web::focus_input(hwnd);
        Ok(())
    }

    fn show_status(&mut self, app: &Rc<RefCell<TrayApp>>) -> Result<(), String> {
        if let Some(h) = self.status_window {
            self.refresh_windows();
            present(h);
            return Ok(());
        }
        let hwnd = create_window_for(
            Kind::Status,
            STATUS_TITLE,
            800,
            620,
            self.hinstance,
            app.clone(),
        )?;
        self.status_window = Some(hwnd);
        self.refresh_windows();
        present(hwnd);
        Ok(())
    }

    fn show_history(&mut self, app: &Rc<RefCell<TrayApp>>) -> Result<(), String> {
        if let Some(h) = self.history {
            self.refresh_windows();
            present(h);
            return Ok(());
        }
        let hwnd = create_window_for(
            Kind::History,
            HISTORY_TITLE,
            800,
            520,
            self.hinstance,
            app.clone(),
        )?;
        self.history = Some(hwnd);
        self.refresh_windows();
        present(hwnd);
        Ok(())
    }

    /// The tray picker: share another display, or Private for one running app
    /// (its executable name). Saved in settings.ini; the session restarts with it.
    fn pick_scope(&mut self, display: Option<u32>, private: Option<String>) -> Result<(), String> {
        let mut settings = self.settings.clone();
        if let Some(n) = display {
            settings.display = n.max(1);
            settings.private_app.clear();
        }
        if let Some(name) = private {
            settings.private_app = name;
        }
        crate::tray::save_settings(&self.settings_path, &settings)?;
        self.settings = settings.clone();
        set_capture(&settings);
        let keys = crate::credentials::keys(&settings);
        self.status.phase = Phase::Starting;
        self.status.line = "Starting".into();
        self.worker.start_session(self.status.demo, None, settings, keys);
        Ok(())
    }

    fn save_settings(&mut self, onboarded: bool, demo: bool) -> Result<(), String> {
        let mut s = self.settings.clone();
        s.onboarded = onboarded;
        s.demo = demo;
        // The first-run screen names everyone who receives data; choosing
        // Continue or Try Demo there is the first acceptance. A company a
        // later change adds is not covered until the user accepts again.
        if s.accepted.is_none() {
            s.accepted = Some(s.recipients());
        }
        tray::save_settings(&self.settings_path, &s)?;
        self.settings = s;
        self.apply_hotkeys();
        Ok(())
    }

    /// A request typed in the Ask page: send it unless a task is running.
    fn submit_ask(&mut self, text: &str) {
        let text = text.trim();
        if text.is_empty() {
            return;
        }
        if self.status.phase == Phase::Running {
            self.status.line = "A task is running. Press Stop first.".into();
            self.refresh_windows();
            return;
        }
        self.worker.ask(text);
        self.status.error = None;
        self.status.answer.clear();
        self.status.task = text.to_string();
        self.status.last_request = Some(text.to_string());
        self.status.phase = Phase::Starting;
        self.status.line = "Sending request".into();
        self.update_tip();
        self.refresh_windows();
    }

    fn window_destroyed(&mut self, kind: Kind, hwnd: HWND) {
        super::web::close(hwnd);
        match kind {
            Kind::Onboarding => {
                if self.onboarding == Some(hwnd) {
                    self.onboarding = None;
                    self.speech_posted = None;
                    self.memory_posted = None;
                }
            }
            Kind::Ask => {
                if self.ask == Some(hwnd) {
                    self.ask = None;
                }
            }
            Kind::Status => {
                if self.status_window == Some(hwnd) {
                    self.status_window = None;
                }
            }
            Kind::History => {
                if self.history == Some(hwnd) {
                    self.history = None;
                }
            }
            Kind::Update => {
                if self.update_window == Some(hwnd) {
                    self.update_window = None;
                    self.update_prompt = None;
                }
            }
            Kind::Tray => {}
        }
    }
}

/// Show a dialog and give it the keyboard focus (the page listens for keys).
fn present(hwnd: HWND) {
    unsafe {
        let _ = ShowWindow(hwnd, SW_SHOWNORMAL);
        let _ = SetForegroundWindow(hwnd);
    }
    super::web::focus(hwnd);
}

fn create_window_for(
    kind: Kind,
    title: &str,
    width: i32,
    height: i32,
    hinstance: HINSTANCE,
    app: Rc<RefCell<TrayApp>>,
) -> Result<HWND, String> {
    let scale = if kind == Kind::Tray { 1.0 } else { dpi_scale() };
    let width = (width as f32 * scale).round().max(1.0) as i32;
    let height = (height as f32 * scale).round().max(1.0) as i32;
    let (x, y) = if kind == Kind::Tray {
        (0, 0)
    } else {
        center_rect(width, height)
    };
    let window_state = Box::new(WindowState { kind, app });
    let ptr = Box::into_raw(window_state);
    let title_w = wide(title);
    let style = if kind == Kind::Tray {
        WS_OVERLAPPED
    } else {
        WS_POPUP | WS_SYSMENU
    };
    let exstyle = if kind == Kind::Tray {
        WINDOW_EX_STYLE(0)
    } else {
        WS_EX_TOOLWINDOW | WS_EX_DLGMODALFRAME
    };
    let hwnd = unsafe {
        CreateWindowExW(
            exstyle,
            class_name(),
            pcwstr(&title_w),
            style,
            x,
            y,
            width,
            height,
            None,
            None,
            Some(hinstance),
            Some(ptr as *const c_void),
        )
    };
    let hwnd = match hwnd {
        Ok(h) => h,
        Err(e) => {
            // The window never existed, so WM_NCDESTROY will not free the state.
            drop(unsafe { Box::from_raw(ptr) });
            return Err(format!("cannot create the {title} window: {e}"));
        }
    };
    if kind != Kind::Tray {
        // Rounded glass corners (also on Windows 10, where DWM does not round).
        let s = width as f32 / 800.0;
        let r = (36.0 * s).round().max(1.0) as i32;
        let region = unsafe { CreateRoundRectRgn(0, 0, width + 1, height + 1, r, r) };
        unsafe {
            let _ = SetWindowRgn(hwnd, Some(region), true);
        }
        let on_message = Box::new(move |message: &str| {
            // The app Rc is the one already held by the window state.
            let app = match state(hwnd) {
                Some(st) => st.app.clone(),
                None => return,
            };
            on_web_message(&app, kind, hwnd, message);
        });
        if let Err(e) = super::web::open(kind, hwnd, width, height, on_message) {
            let _ = unsafe { DestroyWindow(hwnd) };
            return Err(e);
        }
    }
    Ok(hwnd)
}

/// A JSON message from the page in a tray dialog (see `app.tsx`): `ready`
/// asks for the first-run text, the setup catalog, the current status or
/// the history, `ask` sends a request, `saveKey` and `forgetKey` keep a key
/// in the Windows Credential Manager, `demo`/`continue` finish the first
/// run, `quit` quits, `close` closes the Ask, Status or History window,
/// `history` opens the History window, `replay` re-runs a stored title in
/// Dry-run, `copyLog` copies a task's steps, `memory` clears the remembered
/// tasks, `notes` lists/adds/removes/clears per-app notes through the brain,
/// and `drag` moves the window by its header.
fn on_web_message(app: &Rc<RefCell<TrayApp>>, kind: Kind, hwnd: HWND, message: &str) {
    let Ok(value) = serde_json::from_str::<serde_json::Value>(message) else {
        return;
    };
    let Some(kind_of) = value.get("type").and_then(|v| v.as_str()) else {
        return;
    };
    match kind_of {
        "ready" => request_state(app, kind, hwnd),
        "drag" => drag_window(hwnd),
        "ask" if kind == Kind::Ask => {
            let text = value.get("text").and_then(|v| v.as_str()).unwrap_or("");
            if let Ok(mut a) = app.try_borrow_mut() {
                a.submit_ask(text);
            }
        }
        "demo" if kind == Kind::Onboarding => choose_onboarding(app, true),
        "confirm" if kind != Kind::Onboarding => {
            // Now (true) or Cancel (false) on the confirmation prompt.
            let approved = value.get("approved").and_then(|v| v.as_bool()).unwrap_or(false);
            if let Ok(a) = app.try_borrow() {
                a.worker.answer_confirm(approved);
            }
        }
        "live" if kind != Kind::Onboarding => {
            // The popover's Live switch: start or stop the always-on live
            // session (the worker refuses it while local-only speech is on).
            let on = value.get("on").and_then(|v| v.as_bool()).unwrap_or(false);
            if let Ok(a) = app.try_borrow() {
                a.worker.live(on);
            }
        }
        "continue" if kind == Kind::Onboarding => finish_onboarding(app, hwnd, &value),
        "check" if kind == Kind::Onboarding => check_onboarding(app, hwnd, &value),
        "speech" if kind == Kind::Onboarding => {
            let action = value.get("action").and_then(|v| v.as_str()).unwrap_or("");
            let model = value.get("model").and_then(|v| v.as_str()).unwrap_or("");
            if action == "cancel" {
                super::speechmodel::cancel();
                if let Ok(mut a) = app.try_borrow_mut() {
                    a.speech.cancel();
                    a.speech_remove_output.clear();
                    if let Some(h) = a.onboarding {
                        super::web::speech(h, &a.speech, None);
                        a.speech_posted = Some(a.speech.snapshot_json());
                    }
                }
                return;
            }
            if let Ok(mut a) = app.try_borrow_mut() {
                match action {
                    "status" => a.start_speech_job(SpeechJob::Status),
                    "install" if !model.is_empty() => {
                        a.start_speech_job(SpeechJob::Install(model.to_string()))
                    }
                    "remove" if !model.is_empty() => {
                        a.start_speech_job(SpeechJob::Remove(model.to_string()))
                    }
                    _ => {}
                }
            }
        }
        "speechCancel" if kind == Kind::Onboarding => {
            super::speechmodel::cancel();
            if let Ok(mut a) = app.try_borrow_mut() {
                a.speech.cancel();
                a.speech_remove_output.clear();
                if let Some(h) = a.onboarding {
                    super::web::speech(h, &a.speech, None);
                    a.speech_posted = Some(a.speech.snapshot_json());
                }
            }
        }
        "openMicSettings" if kind == Kind::Onboarding => super::audio::open_microphone_settings(),
        "testVoice" if kind == Kind::Onboarding => {
            // Play a test reply in the voice the page has picked (even
            // before Continue saves it): works during first-run setup,
            // before any brain session exists. Speaking may take seconds,
            // so it runs off the UI thread.
            let engine = value
                .get("voice_engine")
                .and_then(|v| v.as_str())
                .and_then(tray::VoiceEngine::parse);
            let voice = value
                .get("voice_name")
                .and_then(|v| v.as_str())
                .map(|v| v.trim().to_string())
                .filter(|v| tray::valid_text(v));
            let mut s = app.try_borrow().map(|a| a.settings.clone()).unwrap_or_default();
            if let Some(engine) = engine {
                s.voice_engine = engine;
            }
            if let Some(voice) = voice {
                s.voice_name = voice;
            }
            let _ = std::thread::Builder::new()
                .name("freefall-test-voice".into())
                .spawn(move || {
                    let _ = super::speech::play_once(&s);
                });
        }
        "saveKey" if kind == Kind::Onboarding => save_key(hwnd, &value),
        "forgetKey" if kind == Kind::Onboarding => {
            let account = value.get("account").and_then(|v| v.as_str()).unwrap_or("");
            let result = if crate::sharing::KEY_ACCOUNTS.contains(&account) {
                crate::credentials::delete(account)
            } else {
                Err("That is not a key account Freefall can forget.".into())
            };
            super::web::message(hwnd, &key_reply(account, result).to_string());
        }
        "quit" if kind == Kind::Onboarding => quit_app(app),
        "stop" if kind != Kind::Onboarding => {
            if let Ok(a) = app.try_borrow() {
                a.worker.stop_task();
            }
        }
        "history" if kind != Kind::Onboarding => {
            if let Ok(mut a) = app.try_borrow_mut() {
                let _ = a.show_history(app);
            }
        }
        "replay" if kind == Kind::History => {
            let text = value.get("text").and_then(|v| v.as_str()).unwrap_or("");
            if let Ok(a) = app.try_borrow() {
                a.worker.replay(text);
            }
        }
        "copyLog" if kind == Kind::History => {
            let text = value.get("text").and_then(|v| v.as_str()).unwrap_or("");
            let _ = super::clipboard::copy_text(text);
        }
        "memory" if kind == Kind::Onboarding => {
            let action = value.get("action").and_then(|v| v.as_str()).unwrap_or("");
            if action == "clear"
                && let Ok(a) = app.try_borrow()
            {
                a.worker.clear_memory();
            } else if action == "refresh"
                && let Ok(a) = app.try_borrow()
            {
                super::web::memory(hwnd, &a.status);
            }
        }
        "notes" if kind == Kind::Onboarding => {
            let action = value.get("action").and_then(|v| v.as_str()).unwrap_or("list");
            if action == "cancel" {
                super::notesmodel::cancel();
            } else {
                let exe = std::env::current_exe().unwrap_or_else(|_| PathBuf::from("freefall-tray.exe"));
                let fallback = std::env::var_os("FREEFALL_WINDOWS_PYTHON")
                    .or_else(|| std::env::var_os("FREEFALL_PYTHON"))
                    .map(PathBuf::from);
                let app_name = value.get("app").and_then(|v| v.as_str());
                let note = value.get("note").and_then(|v| v.as_str());
                match tray::notes_command(&exe, fallback, action, app_name, note) {
                    Ok((program, args)) => {
                        if !super::notesmodel::start(&program, &args) {
                            // One command at a time: the page is disabled
                            // while one runs, so nothing is lost.
                        }
                    }
                    Err(e) => super::web::notes(hwnd, &Answer::failed(&e)),
                }
            }
        }
        "updatePrompt" if kind == Kind::Update => update_prompt_message(app, &value),
        "updateNote" if kind != Kind::Onboarding => {
            let action = value.get("action").and_then(|v| v.as_str()).unwrap_or("");
            if let Ok(mut a) = app.try_borrow_mut() {
                a.update_note_action(app, action);
            }
        }
        "close" if kind != Kind::Tray => {
            let _ = unsafe { DestroyWindow(hwnd) };
        }
        _ => {}
    }
}

/// A button on the update prompt window: its action is one of the
/// prompt's own (the page cannot invent one); an install or a rollback
/// quits this app so the helper can run msiexec without the app in the way.
fn update_prompt_message(app: &Rc<RefCell<TrayApp>>, value: &serde_json::Value) {
    let action = value.get("action").and_then(|v| v.as_str()).unwrap_or("");
    let Some(action) = crate::update::PromptAction::parse(action) else {
        return;
    };
    let leave = match app.try_borrow_mut() {
        Ok(mut a) => a.update_action(app, action),
        Err(_) => return,
    };
    if leave {
        quit_app(app);
    }
}

/// A short key the page uses to match an answer to its check (its own
/// selection), echoed back with the report. Anything else is refused.
fn page_key(value: Option<&serde_json::Value>) -> String {
    value
        .and_then(|v| v.as_str())
        .map(|s| s.chars().filter(|c| !c.is_control()).take(300).collect())
        .unwrap_or_default()
}

/// The choices a page sent (`provider`, `model`, `decider`, `stt`, `voice`,
/// `tunnel`, `tunnelToken`), checked again here: the page is not trusted,
/// so a bad value never becomes the brain's arguments or settings.ini.
fn selection_from_page(value: Option<&serde_json::Value>, base: &Settings) -> Result<Settings, String> {
    let mut s = base.clone();
    let Some(value) = value else {
        return Ok(s);
    };
    let Some(obj) = value.as_object() else {
        return Err("The setup choices could not be read.".into());
    };
    if let Some(p) = obj.get("provider").and_then(|v| v.as_str()) {
        let p = p.trim();
        if let Some(known) = crate::sharing::provider_named(p) {
            s.provider = known.name.into();
        } else if p.contains(':') && tray::valid_spec(p) {
            s.provider = p.to_string();
        } else if !p.is_empty() {
            return Err(format!("{p:?} is not a model Freefall offers."));
        }
    }
    if let Some(m) = obj.get("model").and_then(|v| v.as_str()) {
        let m = m.trim();
        if m.len() > 200 || m.chars().any(|c| c.is_control()) {
            return Err("The model name is too long or holds control characters.".into());
        }
        s.model = m.to_string();
    }
    if let Some(d) = obj.get("decider").and_then(|v| v.as_str()) {
        let d = d.trim();
        if d.is_empty() || d == "local" {
            s.decider = "local".into();
        } else if tray::valid_spec(d) {
            s.decider = d.to_string();
        } else {
            return Err("That safety checker is not one Freefall offers.".into());
        }
    }
    if let Some(t) = obj.get("stt").and_then(|v| v.as_str()) {
        let t = t.trim();
        if !t.is_empty() && !tray::valid_spec(t) {
            return Err("That speech-to-text choice is not one Freefall offers.".into());
        }
        s.stt = t.to_string();
    }
    if let Some(v) = obj.get("voice").and_then(|v| v.as_bool()) {
        s.voice = v;
    }
    if let Some(k) = obj.get("talk_key").and_then(|v| v.as_str()) {
        let k = k.trim();
        if !k.is_empty() {
            s.talk_key =
                tray::Shortcut::parse(k).ok_or("That talk key is not one Freefall offers.")?;
        }
    }
    if let Some(v) = obj.get("open_key") {
        s.open_key = match v {
            serde_json::Value::Null => None,
            serde_json::Value::String(k) if k.trim().is_empty() => None,
            serde_json::Value::String(k) => Some(
                tray::Shortcut::parse(k).ok_or("That open shortcut is not one Freefall offers.")?,
            ),
            _ => return Err("That open shortcut could not be read.".into()),
        };
    }
    if let Some(v) = obj.get("stop_key") {
        s.stop_key = match v {
            serde_json::Value::Null => None,
            serde_json::Value::String(k) if k.trim().is_empty() => None,
            serde_json::Value::String(k) => Some(
                tray::Shortcut::parse(k).ok_or("That stop shortcut is not one Freefall offers.")?,
            ),
            _ => return Err("That stop shortcut could not be read.".into()),
        };
    }
    if let Some(b) = obj.get("memory").and_then(|v| v.as_bool()) {
        s.memory = b;
    }
    if let Some(b) = obj.get("update_daily").and_then(|v| v.as_bool()) {
        s.update_daily = b;
    }
    if let Some(b) = obj.get("web_dom").and_then(|v| v.as_bool()) {
        s.web_dom = b;
    }
    if let Some(m) = obj.get("microphone").and_then(|v| v.as_str()) {
        let m = m.trim();
        if !tray::valid_text(m) {
            return Err("That microphone name is too long or holds control characters.".into());
        }
        s.microphone = m.to_string();
    }
    if let Some(e) = obj.get("voice_engine").and_then(|v| v.as_str()) {
        let e = e.trim();
        if !e.is_empty() {
            s.voice_engine =
                tray::VoiceEngine::parse(e).ok_or("That reply voice engine is not one Freefall offers.")?;
        }
    }
    if let Some(v) = obj.get("voice_name").and_then(|v| v.as_str()) {
        let v = v.trim();
        if !tray::valid_text(v) {
            return Err("That voice name is too long or holds control characters.".into());
        }
        s.voice_name = v.to_string();
    }
    if let Some(l) = obj.get("live_provider").and_then(|v| v.as_str()) {
        let l = l.trim();
        if !l.is_empty() {
            let vendor = crate::sharing::split_spec(l).0;
            if !tray::valid_spec(l) || !tray::LIVE_VENDORS.contains(&vendor) {
                return Err("That Live provider is not one Freefall offers.".into());
            }
            s.live_provider = tray::live_for_app(Some(l));
        }
    }
    if let Some(d) = obj.get("display").and_then(|v| v.as_u64()) {
        s.display = d.clamp(1, 64) as u32;
    }
    if let Some(p) = obj.get("private").and_then(|v| v.as_str()) {
        let p = p.trim();
        if p.is_empty() {
            s.private_app.clear();
        } else if p.len() > 200 || p.chars().any(|c| c.is_control()) || !tray::valid_spec(p) {
            return Err("That app name is not one Freefall can share.".into());
        } else {
            s.private_app = p.to_string();
        }
    }
    if let Some(m) = obj.get("mode").and_then(|v| v.as_str()) {
        let m = m.trim();
        if !m.is_empty() {
            s.mode = Mode::parse(m).ok_or("That input mode is not one Freefall offers.")?;
        }
    }
    if let Some(c) = obj.get("drive").and_then(|v| v.as_bool()) {
        s.drive_consent = c;
    }
    if let Some(c) = obj.get("confirm").and_then(|v| v.as_bool()) {
        s.confirm = c;
    }
    if let Some(n) = obj.get("countdown").and_then(|v| v.as_u64()) {
        s.countdown = n.clamp(1, 10) as u32;
    }
    if let Some(p) = obj.get("pointer_speed").and_then(|v| v.as_str()) {
        let p = p.trim();
        if !p.is_empty() {
            s.pointer_speed = PointerSpeed::parse(p).ok_or("That pointer speed is not one Freefall offers.")?;
        }
    }
    if let Some(b) = obj.get("drawings").and_then(|v| v.as_bool()) {
        s.drawings = b;
    }
    if let Some(b) = obj.get("drawings_visible").and_then(|v| v.as_bool()) {
        s.drawings_visible = b;
    }
    if let Some(b) = obj.get("ocr").and_then(|v| v.as_bool()) {
        s.ocr = b;
    }
    if let Some(b) = obj.get("set_of_mark").and_then(|v| v.as_bool()) {
        s.set_of_mark = b;
    }
    // Drive moves the real pointer: without its opt-in the mode is refused
    // (never quietly a dry run).
    if s.mode == Mode::Drive && !s.drive_consent {
        return Err("Drive mode needs Allow Drive mode first.".into());
    }
    // Each shortcut must be its own safe chord (not Esc, not a Windows
    // shortcut, not a plain key).
    if let Some(c) = tray::shortcut_conflict(s.talk_key, &[]) {
        return Err(c.message);
    }
    if let Some(stop) = s.stop_key
        && let Some(c) = tray::shortcut_conflict(stop, &[Some(s.talk_key)])
    {
        return Err(c.message);
    }
    if let Some(open) = s.open_key
        && let Some(c) = tray::shortcut_conflict(open, &[Some(s.talk_key), s.stop_key])
    {
        return Err(c.message);
    }
    if let Some(u) = obj.get("tunnel").and_then(|v| v.as_str()) {
        let u = u.trim();
        if !u.is_empty()
            && let Some(why) = crate::sharing::tunnel_url_issue(u)
        {
            return Err(why.into());
        }
        s.tunnel_url = u.to_string();
    }
    if !s.tunnel_url.is_empty() {
        let token = obj.get("tunnelToken").and_then(|v| v.as_str()).unwrap_or("").trim();
        if !token.is_empty() {
            if let Some(why) = crate::sharing::tunnel_issue(&s.tunnel_url, token) {
                return Err(why);
            }
        } else if crate::credentials::read(crate::sharing::TUNNEL_ACCOUNT).is_none() {
            return Err("The tunnel token is missing.".into());
        }
    }
    Ok(s)
}

/// The choices plus the acceptance of the disclosure: everyone who receives
/// data with the chosen model must be accepted, or the page has to show the
/// disclosure first (a new recipient asks again).
fn settings_from_page(value: Option<&serde_json::Value>, base: &Settings) -> Result<Settings, String> {
    let mut s = selection_from_page(value, base)?;
    s.onboarded = true;
    s.demo = false;
    let Some(value) = value else {
        return Ok(s); // an older page's Continue: settings.ini's disclosure was shown
    };
    let Some(obj) = value.as_object() else {
        return Ok(s);
    };
    let recips = s.recipients();
    let Some(list) = obj.get("accepted").and_then(|v| v.as_array()) else {
        if recips.is_empty() {
            s.accepted = Some(Vec::new());
            return Ok(s);
        }
        return Err(format!(
            "Accept the disclosure for {} first.",
            crate::sharing::list_names(&recips)
        ));
    };
    let mut accepted = std::collections::BTreeSet::new();
    for item in list {
        let Some(name) = item.as_str() else {
            return Err("The accepted companies could not be read.".into());
        };
        let name = name.trim();
        if name.is_empty() || name.len() > 80 || name.chars().any(|c| c.is_control()) {
            return Err("The accepted companies could not be read.".into());
        }
        accepted.insert(name.to_string());
    }
    let consent = crate::sharing::Consent {
        accepted: Some(accepted),
    };
    if !consent.covers(&recips) {
        let missing = consent.unaccepted(&recips);
        return Err(format!(
            "Accept the disclosure for {} first.",
            crate::sharing::list_names(&missing)
        ));
    }
    s.accepted = consent.accepted.map(|set| set.into_iter().collect());
    Ok(s)
}

/// The page asked for the setup check with its current choices: the brain's
/// `freefall setup --json` runs in the background (never with a key in its
/// arguments) and its answer is posted to the page when it arrives.
fn check_onboarding(app: &Rc<RefCell<TrayApp>>, hwnd: HWND, value: &serde_json::Value) {
    let key = page_key(value.get("key"));
    let chosen = match app.try_borrow() {
        Ok(a) => selection_from_page(value.get("settings"), &a.settings),
        Err(_) => return,
    };
    let s = match chosen {
        Ok(s) => s,
        Err(e) => {
            super::web::message(hwnd, &serde_json::json!({"checksFor": key, "checksError": e}).to_string());
            return;
        }
    };
    let exe = std::env::current_exe().unwrap_or_else(|_| PathBuf::from("freefall-tray.exe"));
    let fallback = std::env::var_os("FREEFALL_WINDOWS_PYTHON")
        .or_else(|| std::env::var_os("FREEFALL_PYTHON"))
        .map(PathBuf::from);
    let saved = crate::credentials::saved(&s.brain_key_accounts());
    let (program, args) = match tray::setup_command(&exe, fallback, &s, &saved) {
        Ok(c) => c,
        Err(e) => {
            super::web::message(hwnd, &serde_json::json!({"checksFor": key, "checksError": e}).to_string());
            return;
        }
    };
    let mut env: Vec<(String, String)> = Vec::new();
    if !s.tunnel_url.is_empty()
        && let Some(token) = crate::credentials::read(crate::sharing::TUNNEL_ACCOUNT)
    {
        env.push((crate::sharing::TUNNEL_ACCOUNT.to_string(), token));
    }
    super::diagnose::start(&program, &args, &env, &key);
}

/// Continue on the page the user finished: the choices are checked and
/// saved (the tunnel token into the Credential Manager, never settings.ini),
/// the first-run window closes and the brain starts.
fn finish_onboarding(app: &Rc<RefCell<TrayApp>>, hwnd: HWND, value: &serde_json::Value) {
    let chosen = match app.try_borrow() {
        Ok(a) => settings_from_page(value.get("settings"), &a.settings),
        Err(_) => return,
    };
    let s = match chosen {
        Ok(s) => s,
        Err(e) => {
            super::web::message(hwnd, &serde_json::json!({"error": e}).to_string());
            return;
        }
    };
    let token = value
        .get("settings")
        .and_then(|v| v.get("tunnelToken"))
        .and_then(|v| v.as_str())
        .map(str::trim)
        .unwrap_or("");
    if !s.tunnel_url.is_empty()
        && !token.is_empty()
        && let Err(e) = crate::credentials::save(crate::sharing::TUNNEL_ACCOUNT, token)
    {
        super::web::message(hwnd, &serde_json::json!({"error": e}).to_string());
        return;
    }
    if let Ok(mut a) = app.try_borrow_mut() {
        a.settings = s;
    }
    choose_onboarding(app, false);
}

/// Save a pasted key in the Windows Credential Manager (never in
/// settings.ini or a log) and tell the page. The key itself is never sent
/// back; only whether it was saved.
fn save_key(hwnd: HWND, value: &serde_json::Value) {
    let account = value.get("account").and_then(|v| v.as_str()).unwrap_or("");
    let key = value.get("key").and_then(|v| v.as_str()).unwrap_or("");
    let result = if crate::sharing::KEY_ACCOUNTS.contains(&account) {
        crate::credentials::save(account, key)
    } else {
        Err("That is not a key account Freefall can save.".into())
    };
    super::web::message(hwnd, &key_reply(account, result).to_string());
}

fn key_reply(account: &str, result: Result<(), String>) -> serde_json::Value {
    match result {
        Ok(()) => serde_json::json!({"keySaved": {"account": account, "ok": true, "error": null}}),
        Err(e) => serde_json::json!({"keySaved": {"account": account, "ok": false, "error": e}}),
    }
}

/// The page just loaded and asked for its first state: answer now, or leave
/// it to the timer when the tray state is borrowed (the window creation
/// holds the borrow while the page loads).
fn request_state(app: &Rc<RefCell<TrayApp>>, kind: Kind, hwnd: HWND) {
    if let Ok(a) = app.try_borrow() {
        send_state(&a, kind, hwnd);
    } else {
        PENDING.with(|p| p.borrow_mut().push((kind, hwnd)));
    }
}

fn send_state(app: &TrayApp, kind: Kind, hwnd: HWND) {
    match kind {
        Kind::Onboarding => {
            super::web::first_run(
                hwnd,
                FIRST_RUN_TEXT,
                &app.settings,
                &app.speech,
                app.open_note.as_deref(),
                app.shortcut_note.as_deref(),
            );
            super::web::memory(hwnd, &app.status);
            super::web::shortcut_notes(hwnd, app.open_note.as_deref(), app.shortcut_note.as_deref());
        }
        Kind::Ask | Kind::Status => {
            super::web::status(hwnd, &app.status);
            super::web::shortcut_notes(hwnd, app.open_note.as_deref(), app.shortcut_note.as_deref());
            if kind == Kind::Ask {
                super::web::update_note(hwnd, app.update_note.as_deref());
            }
        }
        Kind::History => super::web::history(hwnd, &app.status),
        Kind::Update => {
            if let Some(p) = &app.update_prompt {
                super::web::update_prompt(hwnd, p);
            }
        }
        Kind::Tray => {}
    }
}

/// Drag the window by the page's header: the page posts `drag` on a left
/// pointerdown and Windows moves the window as if its title bar were grabbed.
fn drag_window(hwnd: HWND) {
    unsafe {
        let _ = ReleaseCapture();
        SendMessageW(hwnd, WM_NCLBUTTONDOWN, Some(WPARAM(2)), Some(LPARAM(0)));
    }
}

fn copy_tip(dst: &mut [u16; 128], text: &str) {
    dst.fill(0);
    for (i, c) in text.encode_utf16().take(dst.len() - 1).enumerate() {
        dst[i] = c;
    }
}

unsafe extern "system" fn wnd_proc(hwnd: HWND, msg: u32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
    unsafe {
        if msg == WM_NCCREATE {
            let cs = &*(lparam.0 as *const CREATESTRUCTW);
            let p = cs.lpCreateParams as *mut WindowState;
            if !p.is_null() {
                SetWindowLongPtrW(hwnd, GWLP_USERDATA, p as isize);
            }
            // DefWindowProcW also stores the title: returning TRUE on its own
            // leaves every window without one (Windows 10 22H2).
            return DefWindowProcW(hwnd, msg, wparam, lparam);
        }
        if msg == WM_NCDESTROY {
            let p = GetWindowLongPtrW(hwnd, GWLP_USERDATA) as *mut WindowState;
            if !p.is_null() {
                SetWindowLongPtrW(hwnd, GWLP_USERDATA, 0);
                drop(Box::from_raw(p));
            }
            return DefWindowProcW(hwnd, msg, wparam, lparam);
        }
    }
    let Some(st) = state(hwnd) else {
        return unsafe { DefWindowProcW(hwnd, msg, wparam, lparam) };
    };
    let app = st.app.clone();
    let kind = st.kind;

    match kind {
        Kind::Tray => {
            if msg == WM_TIMER {
                if let Ok(mut a) = app.try_borrow_mut() {
                    a.poll(&app);
                }
                return LRESULT(0);
            }
            if msg == WM_SHOW {
                if let Ok(mut a) = app.try_borrow_mut() {
                    if let Some(h) = a.onboarding {
                        present(h);
                    } else {
                        let _ = a.show_ask(&app);
                    }
                } else {
                    DEFERRED.with(|d| d.borrow_mut().push(Action::Show));
                }
                return LRESULT(0);
            }
            if msg == WM_TRAY {
                let mouse = (lparam.0 as u32) & 0xFFFF;
                if mouse == WM_LBUTTONUP || mouse == NIN_SELECT || mouse == NIN_KEYSELECT {
                    if let Ok(mut a) = app.try_borrow_mut() {
                        if let Some(h) = a.onboarding {
                            present(h);
                        } else {
                            let _ = a.show_ask(&app);
                        }
                    } else {
                        DEFERRED.with(|d| d.borrow_mut().push(Action::Show));
                    }
                } else if mouse == WM_RBUTTONUP {
                    show_menu(&app, hwnd);
                }
                return LRESULT(0);
            }
            if msg == WM_COMMAND {
                let id = (wparam.0 & 0xFFFF) as u32;
                if id == CMD_QUIT {
                    if app.try_borrow_mut().is_ok() {
                        quit_app(&app);
                    } else {
                        // A dialog is still being created and its WebView2
                        // pumps messages while the tray is borrowed: post
                        // Quit again for when the tray is free, so the
                        // click is not lost.
                        let _ = unsafe { PostMessageW(Some(hwnd), WM_COMMAND, wparam, lparam) };
                    }
                } else if let Ok(mut a) = app.try_borrow_mut() {
                    a.poll(&app);
                    a.command(&app, id);
                } else {
                    DEFERRED.with(|d| d.borrow_mut().push(Action::Command(id)));
                }
                return LRESULT(0);
            }
            if msg == WM_HOTKEY {
                let id = wparam.0 as i32;
                if let Ok(mut a) = app.try_borrow_mut() {
                    a.poll(&app);
                    if id == HOTKEY_OPEN {
                        let _ = a.show_ask(&app);
                    } else if id == HOTKEY_STOP {
                        a.worker.stop_task();
                    }
                } else if id == HOTKEY_OPEN {
                    DEFERRED.with(|d| d.borrow_mut().push(Action::Command(CMD_ASK)));
                } else if id == HOTKEY_STOP {
                    DEFERRED.with(|d| d.borrow_mut().push(Action::Command(CMD_STOP)));
                }
                return LRESULT(0);
            }
            if msg == WM_CLOSE {
                quit_app(&app);
                return LRESULT(0);
            }
            if msg == WM_DESTROY {
                if let Ok(mut a) = app.try_borrow_mut() {
                    a.remove_tray_icon();
                }
                // remove_tray_icon takes the HWND, so keep the physical
                // window handle for NIM_DELETE here too.
                let nid = NOTIFYICONDATAW {
                    cbSize: std::mem::size_of::<NOTIFYICONDATAW>() as u32,
                    hWnd: hwnd,
                    uID: TRAY_ICON_ID,
                    ..Default::default()
                };
                let _ = unsafe { Shell_NotifyIconW(NIM_DELETE, &nid) };
                unsafe { PostQuitMessage(0) };
                return LRESULT(0);
            }
        }
        Kind::Onboarding | Kind::Ask | Kind::Status | Kind::History | Kind::Update => {
            if msg == WM_CLOSE {
                if kind == Kind::Onboarding {
                    quit_app(&app);
                } else {
                    let _ = unsafe { DestroyWindow(hwnd) };
                }
                return LRESULT(0);
            }
            if msg == WM_DESTROY {
                if let Ok(mut a) = app.try_borrow_mut() {
                    a.window_destroyed(kind, hwnd);
                }
                return LRESULT(0);
            }
        }
    }
    unsafe { DefWindowProcW(hwnd, msg, wparam, lparam) }
}

fn choose_onboarding(app: &Rc<RefCell<TrayApp>>, demo: bool) {
    let windows = {
        let mut a = match app.try_borrow_mut() {
            Ok(a) => a,
            Err(_) => return,
        };
        if let Err(e) = a.save_settings(true, demo) {
            let title = wide("Freefall setup");
            let text = wide(&format!("Settings could not be saved: {e}"));
            unsafe {
                let _ = MessageBoxW(None, pcwstr(&text), pcwstr(&title), MB_OK | MB_ICONERROR);
            }
            return;
        }
        let onboarding = a.onboarding.take();
        let settings = a.settings.clone();
        let keys = crate::credentials::keys(&settings);
        a.status.phase = Phase::Starting;
        a.status.demo = demo;
        a.status.brain_note = None;
        a.status.line = if demo { "Starting Demo".into() } else { "Starting".into() };
        a.update_tip();
        if demo {
            a.worker.start_session(true, Some(DEMO_REQUEST.to_string()), settings, keys);
        } else {
            a.worker.start_session(false, None, settings, keys);
        }
        onboarding
    };
    if let Some(h) = windows {
        let _ = unsafe { ShowWindow(h, SW_HIDE) };
        let _ = unsafe { DestroyWindow(h) };
    }
}

fn show_menu(app: &Rc<RefCell<TrayApp>>, tray: HWND) {
    let menu = match build_menu(app) {
        Ok(m) => m,
        Err(_) => return,
    };
    let mut pt = windows::Win32::Foundation::POINT::default();
    let _ = unsafe { GetCursorPos(&mut pt) };
    let _ = unsafe { SetForegroundWindow(tray) };
    let flags = TPM_RETURNCMD.0 | TPM_RIGHTBUTTON.0;
    let cmd = unsafe { TrackPopupMenuEx(menu, flags, pt.x, pt.y, tray, None) };
    let _ = unsafe { DestroyMenu(menu) };
    let _ = unsafe { PostMessageW(Some(tray), 0, WPARAM(0), LPARAM(0)) };
    let id = cmd.0 as u32;
    if id == 0 {
        return;
    }
    if id == CMD_QUIT {
        quit_app(app);
        return;
    }
    if let Ok(mut a) = app.try_borrow_mut() {
        a.poll(app);
        a.command(app, id);
    } else {
        DEFERRED.with(|d| d.borrow_mut().push(Action::Command(id)));
    }
}

fn build_menu(app: &Rc<RefCell<TrayApp>>) -> Result<HMENU, String> {
    let a = app.borrow();
    let s = &a.status;
    let settings = a.settings.clone();
    let update = a.update.clone();
    let rollback = crate::update::rollback_version(&crate::update::state_path(&a.profile()));
    let menu = unsafe { CreatePopupMenu() }.map_err(|e| format!("cannot create the tray menu: {e}"))?;
    let result = fill_menu(menu, s, &settings, &update, rollback.as_deref());
    if let Err(e) = result {
        let _ = unsafe { DestroyMenu(menu) };
        return Err(e);
    }
    Ok(menu)
}

fn fill_menu(
    menu: HMENU,
    s: &Status,
    settings: &crate::tray::Settings,
    update: &crate::update::Phase,
    rollback: Option<&str>,
) -> Result<(), String> {
    append_menu(menu, MF_STRING | MF_GRAYED, 0, &s.menu_status())?;
    append_menu(
        menu,
        if s.can_ask() { MF_STRING } else { MF_STRING | MF_GRAYED },
        CMD_ASK,
        "Ask…",
    )?;
    append_menu(menu, MF_STRING, CMD_STATUS, "Status…")?;
    append_menu(
        menu,
        if s.history.is_empty() {
            MF_STRING | MF_GRAYED
        } else {
            MF_STRING
        },
        CMD_HISTORY,
        "History…",
    )?;
    append_menu(menu, MF_STRING, CMD_SETUP, "Set up…")?;
    append_menu(
        menu,
        if s.live {
            MF_STRING | MF_CHECKED
        } else if s.phase == Phase::Onboarding {
            MF_STRING | MF_GRAYED
        } else {
            MF_STRING
        },
        CMD_LIVE,
        "Live",
    )?;
    append_menu(menu, MF_SEPARATOR, 0, "")?;
    // The scope picker: a whole display, or Private for one running app.
    for (id, label) in picker_displays() {
        let flags = if settings.private_app.is_empty() && settings.display == id {
            MF_STRING | MF_CHECKED
        } else {
            MF_STRING
        };
        append_menu(menu, flags, CMD_DISPLAY_BASE + id, &label)?;
    }
    for (i, name) in picker_apps().iter().enumerate() {
        let flags = if settings.private_app.eq_ignore_ascii_case(name) {
            MF_STRING | MF_CHECKED
        } else {
            MF_STRING
        };
        append_menu(menu, flags, CMD_APP_BASE + i as u32, &format!("Private: {name}"))?;
    }
    append_menu(menu, MF_SEPARATOR, 0, "")?;
    append_menu(
        menu,
        if s.can_retry() { MF_STRING } else { MF_STRING | MF_GRAYED },
        CMD_RETRY,
        "Retry",
    )?;
    append_menu(
        menu,
        if s.can_stop() { MF_STRING } else { MF_STRING | MF_GRAYED },
        CMD_STOP,
        "Stop",
    )?;
    append_menu(menu, MF_SEPARATOR, 0, "")?;
    // The built-in updater: the item's title follows its phase; the
    // rollback item appears when the new build's brain failed twice.
    let title = crate::update::menu_title(update);
    append_menu(
        menu,
        if crate::update::menu_enabled(update) { MF_STRING } else { MF_STRING | MF_GRAYED },
        CMD_UPDATE,
        &title,
    )?;
    if let Some(old) = rollback {
        append_menu(menu, MF_STRING, CMD_ROLLBACK, &crate::update::rollback_title(old))?;
    }
    append_menu(menu, MF_SEPARATOR, 0, "")?;
    append_menu(menu, MF_STRING, CMD_QUIT, "Quit Freefall")?;
    Ok(())
}

fn append_menu(menu: HMENU, flags: MENU_ITEM_FLAGS, id: u32, text: &str) -> Result<(), String> {
    let w = wide(text);
    unsafe { AppendMenuW(menu, flags, id as usize, pcwstr(&w)) }
        .map_err(|e| format!("cannot add {text} to the tray menu: {e}"))
}

fn quit_app(app: &Rc<RefCell<TrayApp>>) {
    // A speech-model download, a notes command, an update check or a
    // download still running is stopped with the app.
    super::speechmodel::cancel();
    super::notesmodel::cancel();
    super::update::cancel();
    let (windows, tray_hwnd) = {
        let mut a = match app.try_borrow_mut() {
            Ok(a) => a,
            Err(_) => return,
        };
        if a.quitting {
            return;
        }
        a.quitting = true;
        a.worker.quit();
        let windows = [
            a.onboarding.take(),
            a.ask.take(),
            a.status_window.take(),
            a.history.take(),
            a.update_window.take(),
        ]
            .into_iter()
            .flatten()
            .collect::<Vec<_>>();
        let tray = a.tray.take();
        (windows, tray)
    };
    for h in windows {
        let _ = unsafe { DestroyWindow(h) };
    }
    if let Some(tray) = tray_hwnd {
        let _ = unsafe { DestroyWindow(tray) };
    }
    unsafe { PostQuitMessage(0) };
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_window_title_is_wide_and_terminated() {
        let w = wide("Ask Freefall");
        assert_eq!(w.last(), Some(&0));
        assert_eq!(String::from_utf16(&w[..w.len() - 1]).unwrap(), "Ask Freefall");
    }

    #[test]
    fn the_dpi_scale_is_at_least_one() {
        assert!(dpi_scale() >= 1.0);
    }

    #[test]
    fn the_page_can_pick_a_display_or_private_app_but_not_a_bad_name() {
        let base = Settings::default();
        let page = serde_json::json!({"provider": "OpenAI", "display": 2, "private": "notepad"});
        let s = selection_from_page(Some(&page), &base).unwrap();
        assert_eq!((s.display, s.private_app.as_str()), (2, "notepad"));
        let page = serde_json::json!({"display": 0, "private": ""});
        let s = selection_from_page(Some(&page), &base).unwrap();
        assert_eq!((s.display, s.private_app.as_str()), (1, ""));
        let bad = serde_json::json!({"private": "notepad;calc"});
        assert!(selection_from_page(Some(&bad), &base).is_err());
        let bad = serde_json::json!({"display": 500});
        assert_eq!(selection_from_page(Some(&bad), &base).unwrap().display, 64);
    }
}
