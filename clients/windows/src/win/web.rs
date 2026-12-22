//! The web view of the tray windows: WebView2 through wry, hosting the React UI
//! that draws with the Liquid Glass kit (github.com/bilalgursen/liquid-glass,
//! its WebGL2 engine copied verbatim).
//!
//! The page is served from the `freefall://` custom protocol (on Windows,
//! `http://freefall.localhost`): `bin\ui\` holds the built page and
//! `bin\fonts\` the Inter files. The page and the tray app talk in JSON: the
//! page posts `{"type":"ask","text":…}`, `{"type":"demo"}`, `{"type":"continue"}`,
//! `{"type":"saveKey","account":…,"key":…}`, `{"type":"forgetKey","account":…}`,
//! `{"type":"quit"}`, `{"type":"close"}`, `{"type":"drag"}` and `{"type":"ready"}`;
//! the tray app posts the status (`{"status":{…}}`), the first-run sharing
//! text with the setup catalog (`{"firstRun":…,"onboarding":{…}}`) and the
//! answer to a key (`{"keySaved":{…}}`), never a key value.
//!
//! Only the tray thread (the UI thread, a single-threaded COM apartment)
//! touches this module.

use std::borrow::Cow;
use std::cell::RefCell;
use std::collections::HashMap;
use std::ffi::c_void;
use std::num::NonZeroIsize;
use std::path::Path;

use raw_window_handle::{HandleError, HasWindowHandle, RawWindowHandle, Win32WindowHandle, WindowHandle};
use windows::Win32::Foundation::HWND;
use windows::core::PCWSTR;
use wry::dpi::{PhysicalPosition, PhysicalSize};
use wry::http::{Request, Response};
use wry::{Rect, Theme, WebContext, WebView, WebViewBuilder, WebViewBuilderExtWindows, WebViewId};

use super::tray::Kind;
use crate::agent::{Phase, Status};
use crate::sharing;
use crate::tray::{Settings, Shortcut};
use freefall_client_core::voice::{CLOUD_VOICES, SpeechModels};

thread_local! {
    static VIEWS: RefCell<HashMap<isize, WebView>> = RefCell::new(HashMap::new());
    static CONTEXT: RefCell<Option<WebContext>> = const { RefCell::new(None) };
    /// Web views whose window is gone: dropped on the next timer tick, never
    /// inside the page's own message or the window's destroy message (closing
    /// WebView2 from inside its event callbacks can deadlock the UI thread).
    static GRAVEYARD: RefCell<Vec<WebView>> = const { RefCell::new(Vec::new()) };
}

/// A parent window that wry can build the web view's child window on.
struct Parent(isize);

impl HasWindowHandle for Parent {
    fn window_handle(&self) -> Result<WindowHandle<'_>, HandleError> {
        let hwnd = NonZeroIsize::new(self.0).ok_or(HandleError::Unavailable)?;
        let handle = RawWindowHandle::Win32(Win32WindowHandle::new(hwnd));
        // SAFETY: the handle is the tray window's HWND, which outlives the
        // web view: the view is dropped when that window is destroyed.
        Ok(unsafe { WindowHandle::borrow_raw(handle) })
    }
}

fn wide(text: &str) -> Vec<u16> {
    text.encode_utf16().chain(std::iter::once(0)).collect()
}

/// The Windows app theme (`AppsUseLightTheme`; light when it cannot be read).
pub(crate) fn system_dark() -> bool {
    use windows::Win32::System::Registry::{HKEY_CURRENT_USER, RRF_RT_REG_DWORD, RegGetValueW};
    let key = wide("Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize");
    let value = wide("AppsUseLightTheme");
    let mut v: u32 = 1;
    let mut size = 4u32;
    let status = unsafe {
        RegGetValueW(
            HKEY_CURRENT_USER,
            PCWSTR(key.as_ptr()),
            PCWSTR(value.as_ptr()),
            RRF_RT_REG_DWORD,
            None,
            Some(&mut v as *mut u32 as *mut c_void),
            Some(&mut size),
        )
    };
    status.is_ok() && v == 0
}

fn mime(path: &Path) -> &'static str {
    let ext = path
        .extension()
        .map(|e| e.to_string_lossy().to_ascii_lowercase())
        .unwrap_or_default();
    match ext.as_str() {
        "html" => "text/html; charset=utf-8",
        "js" => "text/javascript; charset=utf-8",
        "css" => "text/css; charset=utf-8",
        "otf" => "font/otf",
        "woff2" => "font/woff2",
        "svg" => "image/svg+xml",
        "png" => "image/png",
        "ico" => "image/x-icon",
        "json" => "application/json",
        _ => "application/octet-stream",
    }
}

fn reply(status: u16, kind: &'static str, body: Vec<u8>) -> Response<Cow<'static, [u8]>> {
    let failed: Response<Cow<'static, [u8]>> = Response::new(Cow::Borrowed(&[]));
    Response::builder()
        .status(status)
        .header("Content-Type", kind)
        .header("Cache-Control", "no-store")
        .body(Cow::<[u8]>::Owned(body))
        .unwrap_or(failed)
}

/// The page at the root of the `freefall://` protocol: `bin\ui` for the page,
/// `bin\fonts` for the Inter files. Nothing outside those two folders is served.
fn serve(request: &Request<Vec<u8>>, bin: &Path) -> Response<Cow<'static, [u8]>> {
    let path = request.uri().path();
    let clean = |rel: &str| !rel.contains("..") && !rel.contains('\\');
    let file = if let Some(name) = path.strip_prefix("/fonts/") {
        (clean(name) && !name.is_empty())
            .then(|| bin.join("fonts").join(name))
            .filter(|p| p.is_file())
    } else {
        let rel = path.trim_start_matches('/');
        let rel = if rel.is_empty() { "index.html" } else { rel };
        (clean(rel) && !rel.contains('/'))
            .then(|| bin.join("ui").join(rel))
            .filter(|p| p.is_file())
    };
    // Assets sit in `ui\assets\` (`assets/index-….js`): only that folder is one
    // level deeper, and `clean` already refuses a step up.
    let file = file.or_else(|| {
        let rel = path.strip_prefix("/assets/")?;
        (clean(rel) && !rel.contains('/'))
            .then(|| bin.join("ui").join("assets").join(rel))
            .filter(|p| p.is_file())
    });
    match file.and_then(|p| std::fs::read(&p).ok().map(|bytes| (p, bytes))) {
        Some((p, bytes)) => reply(200, mime(&p), bytes),
        None => reply(404, "text/plain; charset=utf-8", b"not found".to_vec()),
    }
}

/// The WebView2 switches: the privacy switches that keep background traffic
/// off, plus any in `FREEFALL_UI_BROWSER_ARGS` (the MSI proof adds its
/// loopback-only debugging port for that run).
fn browser_args() -> String {
    let mut args = String::from(
        "--disable-background-networking --disable-component-update --disable-sync \
         --disable-domain-reliability --disable-extensions --no-first-run --disable-breakpad",
    );
    if let Ok(extra) = std::env::var("FREEFALL_UI_BROWSER_ARGS") {
        let extra = extra.trim();
        if !extra.is_empty() {
            args.push(' ');
            args.push_str(extra);
        }
    }
    args
}

fn json(text: &str) -> String {
    let mut out = String::with_capacity(text.len() + 2);
    out.push('"');
    for ch in text.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

/// Open the web view of a tray dialog (the window already exists): the built
/// React UI at `freefall://localhost`, in the window's theme. `width` and
/// `height` are the window's client size in physical pixels. `on_message`
/// gets each JSON message the page posts.
pub(crate) fn open(
    kind: Kind,
    hwnd: HWND,
    width: i32,
    height: i32,
    on_message: Box<dyn Fn(&str)>,
) -> Result<(), String> {
    let exe = std::env::current_exe().map_err(|e| format!("current_exe: {e}"))?;
    let bin = exe.parent().map(Path::to_path_buf).unwrap_or_default();
    let dark = crate::theme::dark(system_dark);
    let page = match kind {
        Kind::Onboarding => "onboarding",
        Kind::Ask => "ask",
        Kind::Status => "status",
        Kind::History => "history",
        Kind::Update => "update",
        Kind::Tray => return Ok(()),
    };
    let theme = if dark { "dark" } else { "light" };
    let url = format!("freefall://localhost/index.html?kind={page}&theme={theme}");

    let data = super::brain::paths().data_dir.join("webview2");
    let _ = std::fs::create_dir_all(&data);
    let mut context = CONTEXT.with(|c| c.borrow_mut().take());
    if context.is_none() {
        context = Some(WebContext::new(Some(data)));
    }
    let Some(ctx) = context.as_mut() else {
        return Err("the WebView2 context could not be made".into());
    };
    let protocol_bin = bin.clone();
    let handler = Box::new(move |request: Request<String>| on_message(request.body()));
    let builder = WebViewBuilder::new_with_web_context(ctx)
        .with_bounds(Rect {
            position: PhysicalPosition::<i32>::new(0, 0).into(),
            size: PhysicalSize::<u32>::new(width.max(1) as u32, height.max(1) as u32).into(),
        })
        .with_transparent(true)
        .with_background_color((0, 0, 0, 0))
        .with_theme(if dark { Theme::Dark } else { Theme::Light })
        .with_devtools(false)
        .with_additional_browser_args(browser_args())
        .with_custom_protocol(
            "freefall".to_string(),
            move |_id: WebViewId<'_>, request: Request<Vec<u8>>| serve(&request, &protocol_bin),
        )
        .with_ipc_handler(handler)
        .with_url(&url);
    let parent = Parent(hwnd.0 as isize);
    let built = builder.build_as_child(&parent);
    // The context owns the shared WebView2 environment: keep it for the other
    // tray dialogs, whatever the build says.
    CONTEXT.with(|c| *c.borrow_mut() = context);
    match built {
        Ok(view) => {
            VIEWS.with(|views| {
                views.borrow_mut().insert(hwnd.0 as isize, view);
            });
            Ok(())
        }
        Err(e) => Err(format!("the web view could not be made: {e}")),
    }
}

/// Post a JSON message to the page in a window (the page defines the handler).
fn send(hwnd: HWND, message: &str) {
    let script = format!("window.freefall && window.freefall.receive({message});");
    VIEWS.with(|views| {
        if let Some(view) = views.borrow().get(&(hwnd.0 as isize)) {
            let _ = view.evaluate_script(&script);
        }
    });
}

/// Post the current status to the page (the status pill and the summary panel).
pub(crate) fn status(hwnd: HWND, st: &Status) {
    let phase = match st.phase {
        Phase::Onboarding => "onboarding",
        Phase::Starting => "starting",
        Phase::Ready => "ready",
        Phase::Running => "running",
        Phase::Stopped => "stopped",
        Phase::Error => "error",
    };
    let message = serde_json::json!({
        "status": {
            "phase": phase,
            "line": st.line,
            "summary": st.summary(),
            "sharing": st.sharing,
            "listening": st.listening,
            "live": st.live,
            "live_detail": st.live_detail,
            "live_error": st.live_error,
            "live_note": st.live_note,
            "mic_open": st.listening || st.live,
            "voice_stays_local": st.voice_stays_local,
            "talk_key": st.talk_key.label(),
            "voice_note": st.voice_note,
            "steps": st.current_task().map(|t| serde_json::to_value(&t.steps).unwrap_or_default()).unwrap_or(serde_json::json!([])),
            "recent": serde_json::to_value(st.recent_tasks()).unwrap_or_default(),
        }
    });
    send(hwnd, &message.to_string());
}

/// Post the task history (newest first) to the History window.
pub(crate) fn history(hwnd: HWND, st: &Status) {
    let message = serde_json::json!({ "history": st.history });
    send(hwnd, &message.to_string());
}

/// Post the memory entries (for inspection and Clear) to the setup page.
pub(crate) fn memory(hwnd: HWND, st: &Status) {
    let message = serde_json::json!({
        "memory": {
            "on": st.memory_on,
            "tasks": st.memory_tasks,
            "preferences": st.memory_preferences,
        }
    });
    send(hwnd, &message.to_string());
}

/// Post the per-app notes answer (`notes --json`) to the setup page.
pub(crate) fn notes(hwnd: HWND, answer: &crate::app_notes::Answer) {
    let message = serde_json::json!({ "notes": answer });
    send(hwnd, &message.to_string());
}

/// Post why a shortcut could not be registered (another app holds it).
pub(crate) fn shortcut_notes(hwnd: HWND, open: Option<&str>, shortcut: Option<&str>) {
    let message = serde_json::json!({ "openNote": open, "shortcutNote": shortcut });
    send(hwnd, &message.to_string());
}

/// Post one explicit update prompt (the title, the detail and the buttons
/// with what each does) to the update prompt window.
pub(crate) fn update_prompt(hwnd: HWND, prompt: &crate::update::Prompt) {
    let buttons: Vec<serde_json::Value> = prompt
        .buttons
        .iter()
        .map(|(label, action)| serde_json::json!({ "label": label, "action": action.as_str() }))
        .collect();
    let message = serde_json::json!({
        "updatePrompt": {
            "kind": prompt.kind.as_str(),
            "title": prompt.title,
            "detail": prompt.detail,
            "buttons": buttons,
        }
    });
    send(hwnd, &message.to_string());
}

/// Post (or clear) the one line the Ask page shows when the daily update
/// check found a release.
pub(crate) fn update_note(hwnd: HWND, note: Option<&str>) {
    let message = serde_json::json!({ "updateNote": note });
    send(hwnd, &message.to_string());
}

/// Post the first-run text (the same text `tray.rs` tests), the setup
/// catalog: every provider, the decider choices for the selected model, the
/// key accounts saved in the Windows Credential Manager (names only, never a
/// key), the voice choices (talk keys, microphones, voices and the speech
/// models on disk) and the settings picked so far.
pub(crate) fn first_run(
    hwnd: HWND,
    text: &str,
    settings: &Settings,
    speech: &SpeechModels,
    open_note: Option<&str>,
    shortcut_note: Option<&str>,
) {
    let providers: Vec<serde_json::Value> = sharing::PROVIDERS
        .iter()
        .map(|p| {
            serde_json::json!({
                "name": p.name,
                "vendor": p.vendor,
                "key": p.key_account,
                "model": p.default_model,
                "hint": p.key_hint,
            })
        })
        .collect();
    let deciders: Vec<serde_json::Value> = sharing::decider_options(&settings.provider, &settings.model)
        .into_iter()
        .map(|d| {
            serde_json::json!({
                "name": d.name,
                "spec": d.spec,
                "key": d.key_account,
                "note": d.note,
            })
        })
        .collect();
    let recips = settings.recipients();
    let accepted_set: Option<std::collections::BTreeSet<String>> =
        settings.accepted.as_ref().map(|list| list.iter().cloned().collect());
    let consent = sharing::Consent { accepted: accepted_set };
    let unaccepted = consent.unaccepted(&recips);
    let disclosure = sharing::disclosure_text(&recips, false, settings.memory);
    let new_line = sharing::new_recipients_line(&unaccepted);
    let displays: Vec<serde_json::Value> = super::capture::display_list()
        .into_iter()
        .map(|d| {
            serde_json::json!({
                "id": d.id,
                "width": d.width_pt.round(),
                "height": d.height_pt.round(),
                "scale": d.scale,
            })
        })
        .collect();
    let apps: Vec<String> = crate::winlist::running_apps(&super::probe::windows(), &super::probe::image_path)
        .into_iter()
        .map(|(name, _)| name)
        .take(8)
        .collect();
    let talk_keys: Vec<serde_json::Value> = Shortcut::PRESETS
        .iter()
        .map(|k| serde_json::json!({ "id": k.as_str(), "label": k.label() }))
        .collect();
    let live_providers: Vec<serde_json::Value> = crate::tray::LIVE_PROVIDERS
        .iter()
        .map(|p| {
            serde_json::json!({
                "name": p.name,
                "spec": p.spec,
                "vendor": p.vendor,
                "key": p.key_account,
                "note": p.note,
            })
        })
        .collect();
    let voices: Vec<serde_json::Value> = super::audio::local_voices()
        .into_iter()
        .map(|(id, name)| serde_json::json!({ "id": id, "name": name }))
        .collect();
    let mut catalog = serde_json::json!({
        "providers": providers,
        "deciders": deciders,
        "keysSaved": crate::credentials::saved(sharing::KEY_ACCOUNTS),
        "accepted": settings.accepted,
        "provider": settings.provider,
        "model": settings.model,
        "decider": settings.decider,
        "stt": settings.stt,
        "voice": settings.voice,
        "talk_key": settings.talk_key.as_str(),
        "talk_keys": talk_keys,
        "open_key": settings.open_key.map(|k| k.as_str()),
        "stop_key": settings.stop_key.map(|k| k.as_str()),
        "memory": settings.memory,
        "microphone": settings.microphone,
        "microphones": super::audio::input_devices(),
        "voice_engine": settings.voice_engine.as_str(),
        "voice_name": settings.voice_name,
        "voices": voices,
        "cloud_voices": CLOUD_VOICES,
        "speech": speech.snapshot_json(),
        "live_provider": settings.live_provider,
        "live_providers": live_providers,
        "tunnel": settings.tunnel_url,
        "tunnelSaved": crate::credentials::read(sharing::TUNNEL_ACCOUNT).is_some(),
        "display": settings.display,
        "private": settings.private_app,
        "mode": settings.mode.as_str(),
        "drive": settings.drive_consent,
        "confirm": settings.confirm,
        "countdown": settings.countdown,
        "pointer_speed": settings.pointer_speed.as_str(),
        "drawings": settings.drawings,
        "drawings_visible": settings.drawings_visible,
        "displays": displays,
        "apps": apps,
        "disclosure": {
            "recipients": recips,
            "text": disclosure,
            "unaccepted": unaccepted,
            "newLine": new_line,
        },
    });
    // Added after the macro: one json! call with every field hits the macro
    // recursion limit.
    catalog["openNote"] = serde_json::json!(open_note);
    catalog["shortcutNote"] = serde_json::json!(shortcut_note);
    catalog["update_daily"] = serde_json::json!(settings.update_daily);
    catalog["web_dom"] = serde_json::json!(settings.web_dom);
    catalog["ocr"] = serde_json::json!(settings.ocr);
    catalog["set_of_mark"] = serde_json::json!(settings.set_of_mark);
    let message = format!("{{\"firstRun\":{},\"onboarding\":{catalog}}}", json(text));
    send(hwnd, &message);
}

/// Post the answer to the page's setup check: the brain's report (agent
/// categories, a trusted cloudflared, permissions and the tunnel check,
/// names only) for the selection key the page sent, or why it failed.
/// Post the answer to the page's setup check: the brain's report (agent
/// categories, a trusted cloudflared, permissions and the tunnel check,
/// names only) for the selection key the page sent, or why it failed.
pub(crate) fn checks(hwnd: HWND, key: &str, result: &Result<String, String>) {
    let message = match result {
        Ok(text) => format!("{{\"checksFor\":{},\"checks\":{text}}}", json(key)),
        Err(e) => format!("{{\"checksFor\":{},\"checksError\":{}}}", json(key), json(e)),
    };
    send(hwnd, &message);
}

/// Post the on-device speech models' new state (`speech`) and, when a
/// download just finished ready, the model to use (`speechInstalled`).
pub(crate) fn speech(hwnd: HWND, speech: &SpeechModels, installed: Option<&str>) {
    let mut message = serde_json::json!({ "speech": speech.snapshot_json() });
    if let Some(id) = installed {
        message["speechInstalled"] = serde_json::json!(id);
    }
    send(hwnd, &message.to_string());
}

/// Post one JSON message to the page in a window (a reply to `saveKey` or
/// `forgetKey`).
pub(crate) fn message(hwnd: HWND, message: &str) {
    send(hwnd, message);
}

/// Move the keyboard focus into the web view (a dialog just showed again).
pub(crate) fn focus(hwnd: HWND) {
    VIEWS.with(|views| {
        if let Some(view) = views.borrow().get(&(hwnd.0 as isize)) {
            let _ = view.focus();
        }
    });
}

/// Put the caret in the page's text field (the Ask window, shown again).
pub(crate) fn focus_input(hwnd: HWND) {
    VIEWS.with(|views| {
        if let Some(view) = views.borrow().get(&(hwnd.0 as isize)) {
            let _ = view.evaluate_script("document.querySelector('input')?.focus();");
        }
    });
}

/// The window is going away: drop its web view (the controller closes).
pub(crate) fn close(hwnd: HWND) {
    let view = VIEWS.with(|views| views.borrow_mut().remove(&(hwnd.0 as isize)));
    if let Some(view) = view {
        GRAVEYARD.with(|g| g.borrow_mut().push(view));
    }
}

/// Drop the web views whose window is gone (called from the timer tick).
pub(crate) fn reap() {
    let dead: Vec<WebView> = GRAVEYARD.with(|g| g.borrow_mut().drain(..).collect());
    drop(dead);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn json_escapes_the_first_run_text() {
        assert_eq!(json("say \"hi\"\n\t\\"), "\"say \\\"hi\\\"\\n\\t\\\\\"");
        assert!(json("\u{1}").contains("\\u0001"));
    }

    #[test]
    fn the_protocol_serves_only_bin_ui_and_bin_fonts() {
        let root = std::env::temp_dir().join(format!("freefall-web-{}", std::process::id()));
        let bin = root.join("bin");
        let ui = bin.join("ui");
        std::fs::create_dir_all(ui.join("assets")).unwrap();
        std::fs::create_dir_all(bin.join("fonts")).unwrap();
        std::fs::write(ui.join("index.html"), b"<html>").unwrap();
        std::fs::write(ui.join("assets").join("app.js"), b"js").unwrap();
        std::fs::write(bin.join("fonts").join("Inter-Regular.otf"), b"font").unwrap();
        std::fs::write(root.join("secret.txt"), b"no").unwrap();

        let get = |path: &str| {
            let request = Request::builder().uri(path).body(Vec::new()).unwrap();
            serve(&request, &bin)
        };
        assert_eq!(get("/").status(), 200);
        assert_eq!(get("/index.html").headers()["Content-Type"], "text/html; charset=utf-8");
        assert_eq!(
            get("/assets/app.js").headers()["Content-Type"],
            "text/javascript; charset=utf-8"
        );
        assert_eq!(get("/fonts/Inter-Regular.otf").headers()["Content-Type"], "font/otf");
        assert_eq!(get("/secret.txt").status(), 404);
        assert_eq!(get("/%2e%2e/secret.txt").status(), 404);
        assert_eq!(get("/..%5csecret.txt").status(), 404);
        assert_eq!(get("/assets/../../secret.txt").status(), 404);

        let _ = std::fs::remove_dir_all(root);
    }
}
