//! Each request gets a private brain. Its owner token lives only in the
//! launch pipe and client memory, never in UI state or a file.
use super::*;

use std::io::{BufRead, BufReader, Read};
use std::os::windows::io::AsRawHandle;
use std::os::windows::process::CommandExt;
use std::process::{Child, Command, Stdio};
use std::sync::mpsc::{RecvTimeoutError, TryRecvError};

use freefall_client_core::fakes;
use freefall_client_core::privacy::{self, CaptureScope, TargetBinding};
use freefall_client_core::protocol::BrainEvent;
use freefall_client_core::safety::{ConfirmPolicy, Decision};
use freefall_client_core::session::{Client, ClientConfig};
use freefall_client_core::transport::WsTransport;
use windows::Win32::Foundation::{CloseHandle, HANDLE};
use windows::Win32::System::JobObjects::{
    AssignProcessToJobObject, CreateJobObjectW, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION, JobObjectExtendedLimitInformation, SetInformationJobObject,
};

use crate::app::TargetChoice;
use crate::providers;

const TIMEOUT: Duration = Duration::from_secs(5);
const MAX_PCM: usize = 120 * 24_000 * 2; // server.session.MAX_TALK_S, 24 kHz mono PCM16
const START_FAILED: &str = "The Freefall brain could not start. Check the installed Python and dependencies.";

/// Only a port and a 256-bit hex token may arrive from our child. Never
/// echo the handshake (even when malformed) to the window or logs.
fn endpoint(pipe: impl Read) -> Result<(u16, String), String> {
    let mut line = String::new();
    BufReader::new(pipe.take(96))
        .read_line(&mut line)
        .map_err(|_| START_FAILED)?;
    let (port, token) = line.trim_end().split_once(' ').ok_or(START_FAILED)?;
    let port = port.parse::<u16>().map_err(|_| START_FAILED)?;
    if port == 0 || !line.ends_with('\n') || token.len() != 64 || !token.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err(START_FAILED.into());
    }
    Ok((port, token.into()))
}

/// A brain this app started, in a job that ends its whole process tree when
/// dropped or when the app exits for any reason (a venv's python.exe is a
/// launcher that starts the real interpreter as a child).
struct Brain {
    child: Child,
    job: HANDLE,
}

impl Drop for Brain {
    fn drop(&mut self) {
        // SAFETY: our own job handle, closed once: KILL_ON_JOB_CLOSE ends the tree.
        unsafe {
            let _ = CloseHandle(self.job);
        }
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

fn kill_on_close_job() -> Result<HANDLE, String> {
    // SAFETY: a new unnamed job; the limit struct is sized for the call.
    unsafe {
        let job = CreateJobObjectW(None, None).map_err(|e| format!("brain job: {e}"))?;
        let mut limits = JOBOBJECT_EXTENDED_LIMIT_INFORMATION::default();
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        if let Err(e) = SetInformationJobObject(
            job,
            JobObjectExtendedLimitInformation,
            &limits as *const _ as *const std::ffi::c_void,
            size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
        ) {
            let _ = CloseHandle(job);
            return Err(format!("brain job: {e}"));
        }
        Ok(job)
    }
}

/// A private process rather than whichever service happens to be on 8765.
/// The endpoint is reported only after Windows has assigned its port.
fn start_brain(
    settings: &Settings,
    cancel: &mut impl FnMut() -> Result<(), String>,
) -> Result<(Brain, WsTransport, String), String> {
    let exe = std::env::current_exe().map_err(|e| e.to_string())?;
    let (python, args) = app::brain_launch(&exe, &settings.model, &|k| std::env::var(k).ok(), &|p| p.is_file())
        .ok_or("Install Freefall or set FREEFALL_PYTHON to the Python with Freefall installed.")?;
    let mut cmd = Command::new(python);
    cmd.args(args)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .env_clear();
    // In particular, never inherit API keys, FREEFALL_* settings (including
    // endpoint overrides), Python path overrides, or the user's proxy vars.
    for name in [
        "SystemRoot",
        "WINDIR",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "TEMP",
        "TMP",
    ] {
        if let Some(value) = std::env::var_os(name) {
            cmd.env(name, value);
        }
    }
    if let Some(env) = providers::key_env(&settings.model) {
        let key = read_key(env)
            .filter(|k| !k.trim().is_empty())
            .ok_or("Save an API key in Settings before using this provider.")?;
        cmd.env(env, key);
    }
    const CREATE_NO_WINDOW: u32 = 0x0800_0000;
    let job = kill_on_close_job()?;
    let child = match cmd.creation_flags(CREATE_NO_WINDOW).spawn() {
        Ok(c) => c,
        Err(e) => {
            // SAFETY: our own job, unused.
            unsafe {
                let _ = CloseHandle(job);
            }
            return Err(format!("Cannot start Freefall: {e}"));
        }
    };
    let mut brain = Brain { child, job };
    // SAFETY: our job and the child's live process handle. The Python
    // process also exits on stdin EOF when a venv uses a separate launcher.
    unsafe { AssignProcessToJobObject(job, HANDLE(brain.child.as_raw_handle())) }
        .map_err(|e| format!("brain job: {e}"))?;
    let pipe = brain.child.stdout.take().ok_or(START_FAILED)?;
    let (send, ready) = mpsc::channel();
    std::thread::spawn(move || {
        let _ = send.send(endpoint(pipe));
    });
    let started = Instant::now();
    loop {
        cancel()?;
        if started.elapsed() > Duration::from_secs(30) {
            return Err("The brain did not start within 30 s.".into());
        }
        match ready.recv_timeout(Duration::from_millis(40)) {
            Ok(endpoint) => {
                let (port, token) = endpoint?;
                let socket = WsTransport::connect(&format!("ws://127.0.0.1:{port}/v1/session"), TIMEOUT)?;
                if brain.child.try_wait().map_err(|_| START_FAILED)?.is_some() {
                    return Err(START_FAILED.into());
                }
                return Ok((brain, socket, token));
            }
            Err(RecvTimeoutError::Disconnected) => return Err(START_FAILED.into()),
            Err(RecvTimeoutError::Timeout) => {}
        }
    }
}

/// The app a session works in (see `app::choose_target`), bound by pid and
/// start time like `--private`.
fn resolve_target(s: &Settings, front: Option<isize>) -> Result<Option<(TargetBinding, String)>, String> {
    match app::choose_target(s, front) {
        TargetChoice::None => Ok(None),
        TargetChoice::Named(name) => Ok(Some((win::find_target(&name)?, name))),
        TargetChoice::Front(h) => {
            let (pid, _) = win::probe::owner_of(win::probe::hwnd(h));
            let start_time = win::probe::start_time(pid).ok_or("The app you were using has closed.")?;
            let name = win::probe::image_path(pid)
                .map(|p| app::app_name(&p))
                .unwrap_or_default();
            Ok(Some((TargetBinding { pid, start_time }, name)))
        }
        TargetChoice::Missing => Err("Background works in the app you are using: click that app, then ask \
             again with Ctrl+Space, or set an app for Private mode."
            .into()),
    }
}

enum Request {
    Text(String),
    Speech(Vec<u8>, Option<[f64; 2]>),
}

/// Never submit a request against a missing or stale private window.
fn capture(c: &mut Client<WsTransport>) -> Result<(), String> {
    if !c.capture_once()? {
        return Err("The selected window is not available. No further frames were sent.".into());
    }
    Ok(())
}

fn run_task(
    settings: &Settings,
    front: Option<isize>,
    request: Request,
    ui: impl Fn(ToUi) + Clone + 'static,
    mut cancel: impl FnMut() -> Result<(), String>,
) -> Result<(), String> {
    providers::validate(&settings.model)?;
    let demo = settings.model == app::DEMO_MODEL;
    if !demo && settings.needs_disclosure() {
        return Err("Confirm who will receive your screen before starting.".into());
    }
    let mut cfg = ClientConfig::new(crate::CLIENT_NAME);
    cfg.mode = if demo { Mode::DryRun } else { settings.mode };
    if cfg.mode == Mode::Drive {
        if !settings.drive_allowed {
            return Err("Drive needs your permission for each request.".into());
        }
        cfg.drive_consent = true;
    }
    if matches!(&request, Request::Speech(..))
        && !matches!(settings.model.split(':').next(), Some("openai" | "gemini" | "deepseek"))
    {
        return Err("Voice input needs an OpenAI, Gemini or DeepSeek model.".into());
    }

    cancel()?;
    // Bind before starting Python so a newly opened window cannot silently
    // become the target while the user waits. No hooks or OS probes for Demo.
    let target = if demo { None } else { resolve_target(settings, front)? };
    let monitor = if demo {
        None
    } else {
        Some(win::monitor::Monitor::start().map_err(|e| format!("Esc twice unavailable ({e}). Nothing ran."))?)
    };
    ui(ToUi::Status("Starting the brain".into()));
    let (_brain, socket, token) = start_brain(settings, &mut cancel)?;
    cfg.owner_token = Some(token);
    let backends = if demo {
        fakes::backends(None).0
    } else {
        win::backends(target.as_ref().map(|(b, _)| *b), settings.mode == Mode::Background)?
    };
    if let Some((binding, name)) = &target {
        let displays = backends.capture.displays();
        let display = match displays.as_slice() {
            [only] => only.id,
            _ => privacy::private_display(*binding, &displays, &backends.capture.windows())
                .ok_or("The selected window is not visible on a display.")?,
        };
        cfg.scope = CaptureScope::Private {
            display,
            binding: *binding,
            name: name.clone(),
        };
    }
    cfg.confirm = ConfirmPolicy::Ask;
    let mut c = Client::new(cfg, socket, backends);
    if let Some(m) = monitor {
        c.set_user_monitor(Box::new(move || m.drain()));
    }
    let ask = ui.clone();
    c.set_confirm_asker(Box::new(move |r| {
        let (tx, answer) = mpsc::channel();
        let seconds = app::confirm_wait(r.countdown_s, app::COUNTDOWN_S);
        ask(ToUi::Confirm {
            summary: r.summary.clone(),
            seconds,
            reply: tx,
        });
        answer.recv_timeout(Duration::from_secs_f64(seconds)).unwrap_or(false)
    }));
    let show = ui.clone();
    c.set_command_observer(Box::new(move |cmd, at, mapping| {
        if demo {
            show(ToUi::Line(format!("Demo · {}", cmd.line)));
        } else {
            match mapping.and_then(|m| app::ink(&cmd.line, &m)) {
                Some(ink) => show(ToUi::Ink(ink)),
                None => show(ToUi::Point(at, cmd.line.clone())),
            }
        }
    }));
    let created = c.start(TIMEOUT)?;
    if created.provider.as_deref() != Some(settings.model.as_str()) || created.decider.as_deref() != Some("local") {
        return Err("The brain reported different settings. No frame was sent.".into());
    }
    // Session.create also emits Listening. Consume this initial label before
    // the request, or the end-of-task handler would drop a brand-new session.
    if !matches!(c.pump(TIMEOUT)?, Some(BrainEvent::Label(l)) if l.label == "Listening") {
        return Err("The brain did not finish starting.".into());
    }
    ui(ToUi::Status(if demo {
        "Demo · offline".into()
    } else if let Some((_, name)) = target {
        format!("Sharing only {name}")
    } else {
        "Sharing the full screen".into()
    }));
    let mut check = |c: &mut Client<WsTransport>| {
        cancel()?;
        match c.poll_user()? {
            Decision::KillAll => Err("Stopped: Esc pressed twice".to_string()),
            Decision::Interrupt => Err("Stopped: user took over".to_string()),
            Decision::Ignore => Ok(()),
        }
    };
    check(&mut c)?;
    capture(&mut c)?;
    check(&mut c)?;
    match request {
        // Even "click" or "open ..." runs the same fixture in Demo.
        Request::Text(text) => c.send_text(if demo { "Demo request" } else { &text })?,
        Request::Speech(pcm, pointer) => {
            for chunk in pcm.chunks(48_000) {
                check(&mut c)?;
                c.send_audio(chunk)?;
            }
            c.end_audio(pointer)?;
        }
    }
    let started = Instant::now();
    let mut last_frame = started;
    // The Client drops before the child, releasing all held keys and
    // buttons on every return path, including cancellation or a lost brain.
    loop {
        check(&mut c)?;
        if let Some(event) = c.pump(Duration::from_millis(40))? {
            if let Some(u) = app::describe(&event) {
                ui(u);
            }
            if app::task_ended(&event) || matches!(event, BrainEvent::Error(_)) {
                return Ok(());
            }
        }
        if c.stopped() {
            return Err("Stopped: Esc pressed twice".into());
        }
        if started.elapsed() > Duration::from_secs(180) {
            return Err("Stopped: task timed out".into());
        }
        if last_frame.elapsed() >= Duration::from_secs(1) {
            check(&mut c)?;
            capture(&mut c)?;
            last_frame = Instant::now();
        }
    }
}

/// One explicit Target -> Task or Target -> audio -> AudioEnd at a time.
/// Stop discards unsubmitted audio and a late chunk cannot reopen a session.
pub(super) fn worker(rx: Receiver<ToWorker>, ui: impl Fn(ToUi) + Clone + 'static, mut settings: Settings) {
    if let Err(e) = win::init() {
        ui(ToUi::Line(e));
        return ui(ToUi::Idle);
    }
    settings.drive_allowed = false;
    let mut next = None;
    let mut front = None;
    let mut recording = None;
    while let Some(msg) = next.take().or_else(|| rx.recv().ok()) {
        let request = match msg {
            ToWorker::Quit => break,
            ToWorker::Target(h) => {
                front = h;
                recording = Some(Vec::new());
                continue;
            }
            ToWorker::Task(text) => Request::Text(text),
            ToWorker::Audio(chunk) => {
                let Some(pcm) = &mut recording else { continue };
                if pcm.len() + chunk.len() > MAX_PCM {
                    recording = None;
                    settings.drive_allowed = false;
                    ui(ToUi::Line("Stopped: recording exceeded 120 s.".into()));
                    ui(ToUi::Idle);
                } else {
                    pcm.extend(chunk);
                }
                continue;
            }
            ToWorker::AudioEnd(pointer) => {
                let Some(pcm) = recording.take() else { continue };
                if pcm.is_empty() {
                    settings.drive_allowed = false;
                    ui(ToUi::Line("No microphone audio received.".into()));
                    ui(ToUi::Idle);
                    continue;
                }
                Request::Speech(pcm, pointer)
            }
            ToWorker::Stop => {
                recording = None;
                settings.drive_allowed = false;
                ui(ToUi::Status("Stopped".into()));
                ui(ToUi::Idle);
                continue;
            }
            ToWorker::Reconfigure(s) => {
                recording = None;
                settings = s;
                continue;
            }
        };
        recording = None;
        let result = run_task(&settings, front.take(), request, ui.clone(), || {
            loop {
                match rx.try_recv() {
                    Err(TryRecvError::Empty) => return Ok(()),
                    Err(TryRecvError::Disconnected) | Ok(ToWorker::Quit) => {
                        next = Some(ToWorker::Quit);
                        return Err("Stopped".into());
                    }
                    Ok(ToWorker::Stop) => return Err("Stopped".into()),
                    Ok(ToWorker::Audio(_) | ToWorker::AudioEnd(_)) => continue,
                    Ok(other) => {
                        next = Some(other);
                        return Err("Stopped: settings or target changed".into());
                    }
                }
            }
        });
        settings.drive_allowed = false;
        if let Err(e) = result {
            ui(ToUi::Line(e));
        }
        ui(ToUi::Idle);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    #[ignore = "set FREEFALL_PYTHON to the venv with Freefall installed"]
    fn offline_demo_end_to_end() {
        let settings = Settings {
            model: app::DEMO_MODEL.into(),
            // Even stale settings must not enable real input or capture in Demo.
            mode: Mode::Drive,
            drive_allowed: true,
            private: "this-window-does-not-exist".into(),
            ..Default::default()
        };
        let (requests, rx) = mpsc::channel();
        let (events, messages) = mpsc::channel();
        let thread = std::thread::spawn(move || {
            worker(rx, move |m| events.send(m).unwrap(), settings);
        });
        for _ in 0..2 {
            requests.send(ToWorker::Target(None)).unwrap();
            requests.send(ToWorker::Task("Demo request".into())).unwrap();
            let mut lines = Vec::new();
            loop {
                match messages.recv_timeout(Duration::from_secs(40)).unwrap() {
                    ToUi::Idle => break,
                    ToUi::Line(s) | ToUi::Say(s) | ToUi::Status(s) => lines.push(s),
                    _ => panic!("a demo must not show overlays or request permission"),
                }
            }
            assert!(lines.iter().any(|s| s.contains("click 640 360")), "{lines:?}");
            assert!(lines.iter().any(|s| s.starts_with("Done: ")), "{lines:?}");
        }
        requests.send(ToWorker::Quit).unwrap();
        thread.join().unwrap();
    }

    /// Native transport and real desktop brain, synthetic capture and input.
    /// Unlike the app's normal Demo mode this proves a granted Drive request
    /// makes it all the way through dispatch into the input backend.
    #[test]
    #[ignore = "set FREEFALL_PYTHON to the venv with Freefall installed"]
    fn authenticated_drive_posts_to_fixture_only() {
        let (_brain, socket, token) = start_brain(&Settings::default(), &mut || Ok(())).unwrap();
        let mut cfg = ClientConfig::new(crate::CLIENT_NAME);
        cfg.owner_token = Some(token);
        cfg.mode = Mode::Drive;
        cfg.drive_consent = true;
        let (fake, handles) = fakes::backends(None);
        let mut client = Client::new(cfg, socket, fake);
        let created = client.start(TIMEOUT).unwrap();
        assert_eq!(created.provider.as_deref(), Some("fake:demo"));
        assert!(matches!(client.pump(TIMEOUT).unwrap(),Some(BrainEvent::Label(l)) if l.label=="Listening"));
        capture(&mut client).unwrap();
        // "scroll down" is an instant command from the user. It never uses
        // a scripted planner, which is correctly denied in Drive.
        client.send_text("scroll down").unwrap();
        // The fake capture always returns the same image. The brain must
        // acknowledge dispatch but must not report a successful scroll.
        let mut unchanged = false;
        let start = Instant::now();
        while start.elapsed() < Duration::from_secs(12) {
            if let Some(event) = client.pump(Duration::from_millis(100)).unwrap() {
                if let BrainEvent::Error(e) = &event {
                    assert_eq!(e.code, "instant");
                    assert!(e.message.contains("nothing on screen moved"), "{}", e.message);
                    unchanged = true;
                    break;
                }
                if let BrainEvent::TaskUpdated(t) = &event {
                    assert_ne!(t.state, "done", "the fixture never moves");
                }
            }
            if !handles.posted.borrow().is_empty() {
                capture(&mut client).unwrap();
            }
        }
        let events = handles.posted.borrow();
        assert!(unchanged && !events.is_empty(), "{events:?}");
        assert!(events.iter().all(|(m, _)| *m == Mode::Drive));
        assert!(
            events
                .iter()
                .any(|(_, e)| matches!(e, freefall_client_core::plan::PlannedEvent::MouseMove { .. }))
        );
        assert!(
            events
                .iter()
                .any(|(_, e)| matches!(e, freefall_client_core::plan::PlannedEvent::Scroll { .. }))
        );
        assert!(handles.held.borrow().is_empty());
    }

    #[test]
    fn real_requests_require_disclosure_and_a_fresh_drive_grant() {
        let mut settings = Settings {
            model: "ollama:qwen3-vl:8b".into(),
            mode: Mode::Drive,
            ..Default::default()
        };
        let refuse = |s: &Settings| run_task(s, None, Request::Text("demo".into()), |_| {}, || Ok(())).unwrap_err();
        assert!(refuse(&settings).contains("Confirm who"));
        settings.disclosed_to = Some(settings.provider());
        assert!(refuse(&settings).contains("Drive needs"));
    }

    #[test]
    fn handshake_validates_the_pipe_without_echoing_its_content() {
        let token = "c".repeat(64);
        let line = format!("53210 {token}\r\n");
        assert_eq!(endpoint(line.as_bytes()), Ok((53210, token.clone())));
        for malformed in [
            format!("0 {token}\n"),
            format!("65536 {token}\n"),
            format!("10 {token}"),
            "10 short\n".into(),
        ] {
            assert_eq!(endpoint(malformed.as_bytes()).unwrap_err(), START_FAILED);
        }
    }
}
