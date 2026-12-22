//! End to end on a real Windows desktop (the windows-latest runner): the real
//! backends against the Win32 fixture app and the real brain with a scripted
//! fake model. Private mode, background mode: the client reads the fixture's
//! UI Automation tree, the scripted planner types into the Name field and
//! presses the button by element number, and the fixture reports the press.
//! Also: a full-screen frame, and the hooks seeing Esc twice.
//!
//! These inject input and capture the screen, so they only run when
//! FREEFALL_WINDOWS_E2E=1 (CI sets it); elsewhere they return at once. With
//! it set, the Private-mode test needs FREEFALL_PYTHON pointing at a Python
//! with the brain installed, and fails without it rather than skipping.
#![cfg(windows)]

use std::cell::RefCell;
use std::io::{BufRead, BufReader};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::rc::Rc;
use std::sync::mpsc::{Receiver, channel};
use std::time::{Duration, Instant};

use freefall_client_core::backend::{Accessibility, AxAction, Backends, Capture, Frame};
use freefall_client_core::privacy::{self, AxNode, CapturePlan, CaptureScope, TargetBinding, WindowInfo};
use freefall_client_core::protocol::{AxElement, BrainEvent, DisplayInfo, Mode};
use freefall_client_core::safety::{Decision, InputArbiter};
use freefall_client_core::transport::{Incoming, MemTransport, Transport, WsTransport, mem_pair};
use freefall_client_core::{Client, ClientConfig};
use freefall_windows::{CLIENT_NAME, win};
use serde_json::{Value, json};
use windows::Win32::UI::Input::KeyboardAndMouse::GetAsyncKeyState;

const SECRET: &str = "fixture-secret-7f3a";

fn enabled() -> bool {
    if std::env::var("FREEFALL_WINDOWS_E2E").as_deref() != Ok("1") {
        eprintln!("skipped: set FREEFALL_WINDOWS_E2E=1 on a Windows desktop you can give to the test");
        return false;
    }
    true
}

fn repo() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..").join("..")
}

struct Proc(Child);

impl Drop for Proc {
    fn drop(&mut self) {
        drop(self.0.stdin.take());
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

fn lines(child: &mut Child) -> Receiver<String> {
    let (tx, rx) = channel();
    let out = child.stdout.take().unwrap();
    std::thread::spawn(move || {
        for line in BufReader::new(out).lines().map_while(Result::ok) {
            if tx.send(line).is_err() {
                break;
            }
        }
    });
    rx
}

/// The real brain with the scripted fake model, reading its replies from `script`.
/// Only called once `enabled()`: with FREEFALL_WINDOWS_E2E=1 a missing
/// FREEFALL_PYTHON fails the test, so a CI step without it cannot pass by
/// skipping.
fn brain(script: &PathBuf) -> (Proc, String) {
    let python = std::env::var("FREEFALL_PYTHON")
        .expect("FREEFALL_WINDOWS_E2E=1 needs FREEFALL_PYTHON: a Python with the brain installed");
    let root = repo();
    let data = root.join(".scratch").join("fake-brain-windows");
    std::fs::create_dir_all(&data).unwrap();
    let mut child = Command::new(python)
        .arg(root.join("clients").join("scripts").join("fake_brain.py"))
        .args(["--provider", "fake:scripted", "--data-dir"])
        .arg(&data)
        .current_dir(&root)
        .env("FREEFALL_FAKE_SCRIPT_FILE", script)
        .env_remove("OPENAI_API_KEY")
        .env_remove("ANTHROPIC_API_KEY")
        .env_remove("GEMINI_API_KEY")
        .env_remove("OPENROUTER_API_KEY")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit())
        .spawn()
        .expect("start the fake brain");
    let rx = lines(&mut child);
    let line = rx
        .recv_timeout(Duration::from_secs(30))
        .expect("fake brain printed no port");
    let port = line
        .trim()
        .strip_prefix("PORT ")
        .unwrap_or_else(|| panic!("fake brain said {line:?}"))
        .to_string();
    (Proc(child), format!("ws://127.0.0.1:{port}/v1/session"))
}

struct Fixture {
    _proc: Proc,
    pid: u32,
    out: Receiver<String>,
}

fn fixture() -> Fixture {
    let mut child = Command::new(env!("CARGO_BIN_EXE_freefall-fixture"))
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .expect("start the fixture");
    let out = lines(&mut child);
    let ready = out.recv_timeout(Duration::from_secs(10)).expect("fixture not ready");
    let pid = ready
        .strip_prefix("ready pid=")
        .and_then(|p| p.parse().ok())
        .unwrap_or_else(|| panic!("{ready:?}"));
    Fixture {
        _proc: Proc(child),
        pid,
        out,
    }
}

/// Records every tree the real backend returns.
struct RecordingAx {
    inner: Box<dyn Accessibility>,
    trees: Rc<RefCell<Vec<Vec<AxNode>>>>,
    reads: Rc<RefCell<Vec<TargetBinding>>>,
}

impl Accessibility for RecordingAx {
    fn tree(&mut self, target: TargetBinding, region: [f64; 4], frame: [u32; 2]) -> Result<Vec<AxNode>, String> {
        self.reads.borrow_mut().push(target);
        let t = self.inner.tree(target, region, frame)?;
        self.trees.borrow_mut().push(t.clone());
        Ok(t)
    }
    fn act(&mut self, target: TargetBinding, element: &AxElement, action: &AxAction) -> Result<&'static str, String> {
        self.inner.act(target, element, action)
    }
}

/// Owner, width and height of one captured frame.
type FrameRecord = (Option<TargetBinding>, u32, u32);

/// Records the owner and size of every frame.
struct RecordingCapture {
    inner: Box<dyn Capture>,
    frames: Rc<RefCell<Vec<FrameRecord>>>,
}

impl Capture for RecordingCapture {
    fn displays(&self) -> Vec<DisplayInfo> {
        self.inner.displays()
    }
    fn display_bounds(&self, display: u32) -> Option<[f64; 4]> {
        self.inner.display_bounds(display)
    }
    fn windows(&self) -> Vec<WindowInfo> {
        self.inner.windows()
    }
    fn grab(&mut self, display: u32, plan: &CapturePlan) -> Result<Frame, String> {
        let f = self.inner.grab(display, plan)?;
        assert_eq!(&f.jpeg[..2], &[0xFF, 0xD8], "a JPEG");
        self.frames.borrow_mut().push((f.owner, f.width, f.height));
        Ok(f)
    }
}

fn values(nodes: &[AxNode], out: &mut Vec<String>) {
    for n in nodes {
        out.extend(n.value.clone());
        out.extend(n.title.clone());
        out.extend(n.label.clone());
        values(&n.children, out);
    }
}

#[test]
fn private_background_session_types_and_presses_through_ui_automation() {
    if !enabled() {
        return;
    }
    let script = repo().join(".scratch").join("windows-e2e-script.txt");
    std::fs::create_dir_all(script.parent().unwrap()).unwrap();
    std::fs::write(&script, "done \"nothing yet\"\n").unwrap();
    let (_brain, url) = brain(&script);
    win::init().unwrap();
    let fx = fixture();

    let deadline = Instant::now() + Duration::from_secs(10);
    let target = loop {
        match win::find_target("freefall-fixture") {
            Ok(t) => break t,
            Err(e) if Instant::now() > deadline => panic!("{e}"),
            Err(_) => std::thread::sleep(Duration::from_millis(100)),
        }
    };
    assert_eq!(target.pid, fx.pid);

    // A Background session: focus-stealing UIA actions are refused (#747);
    // typing (SetValue) and pressing (Invoke) still run.
    let mut b = win::backends(Some(target), true).unwrap();
    let trees = Rc::new(RefCell::new(Vec::new()));
    let reads = Rc::new(RefCell::new(Vec::new()));
    let frames = Rc::new(RefCell::new(Vec::new()));
    b.ax = Box::new(RecordingAx {
        inner: b.ax,
        trees: trees.clone(),
        reads: reads.clone(),
    });
    b.capture = Box::new(RecordingCapture {
        inner: b.capture,
        frames: frames.clone(),
    });

    let mut cfg = ClientConfig::new(CLIENT_NAME);
    cfg.mode = Mode::Background;
    cfg.scope = CaptureScope::Private {
        display: 1,
        binding: target,
        name: "freefall-fixture".into(),
    };
    assert_eq!(cfg.platform.as_deref(), Some("windows"));
    let t = WsTransport::connect(&url, Duration::from_secs(5)).unwrap();
    let mut c = Client::new(cfg, t, b);
    c.start(Duration::from_secs(10)).unwrap();
    assert!(c.capture_once().unwrap(), "first Private-mode frame: {:?}", c.log);

    // Number the elements exactly as the client did, then script the planner.
    let (owner, w, h) = *frames.borrow().last().unwrap();
    assert_eq!(owner, Some(target), "Private-mode frames come from the target only");
    let tree = trees.borrow().last().unwrap().clone();
    let (table, _) = privacy::element_table(&tree, target, [w, h]);
    let field = table
        .iter()
        .find(|e| e.role == "field")
        .unwrap_or_else(|| panic!("no field in {table:?}"));
    let button = table
        .iter()
        .find(|e| e.title.as_deref() == Some("Press me"))
        .unwrap_or_else(|| panic!("no button in {table:?}"));
    assert_eq!(
        table.iter().filter(|e| e.role == "field").count(),
        1,
        "the password field is never listed: {table:?}"
    );
    std::fs::write(
        &script,
        format!(
            "type #{} \"hello from freefall\"\npress #{}\ndone \"typed and pressed\"\n",
            field.n.unwrap(),
            button.n.unwrap()
        ),
    )
    .unwrap();

    c.send_text("fill in the name and press the button").unwrap();
    let deadline = Instant::now() + Duration::from_secs(40);
    let mut last = Instant::now();
    loop {
        assert!(
            Instant::now() < deadline,
            "task did not finish: {:?} {:?}",
            c.results,
            c.log
        );
        if let Some(BrainEvent::TaskUpdated(t)) = c.pump(Duration::from_millis(100)).unwrap()
            && t.state == "done"
        {
            break;
        }
        if last.elapsed() > Duration::from_millis(500) {
            c.capture_once().unwrap();
            last = Instant::now();
        }
    }
    let via: Vec<String> = c
        .results
        .iter()
        .map(|r| r.observed.as_ref().map(|o| o["via"].to_string()).unwrap_or_default())
        .collect();
    assert!(c.results.iter().all(|r| r.ok), "{:?}", c.results);
    assert!(via.iter().any(|v| v.contains("ax-value")), "{via:?}");
    assert!(via.iter().any(|v| v.contains("ax-press")), "{via:?}");
    let pressed = fx
        .out
        .recv_timeout(Duration::from_secs(5))
        .expect("the fixture saw no press");
    assert_eq!(pressed, "pressed name=hello from freefall");

    // Privacy: the secret never left the client, nothing else was read.
    let mut seen = Vec::new();
    for t in trees.borrow().iter() {
        values(t, &mut seen);
    }
    assert!(
        !seen.iter().any(|v| v.contains(SECRET)),
        "the password field was read: {seen:?}"
    );
    assert!(reads.borrow().iter().all(|r| *r == target));
    assert!(frames.borrow().iter().all(|(o, _, _)| *o == Some(target)));
}

#[test]
fn full_screen_capture_sends_the_primary_display() {
    if !enabled() {
        return;
    }
    // Each step is logged first, so a crash in native code names its call.
    eprintln!("capture e2e: backends");
    win::init().unwrap();
    let mut b = win::backends(None, false).unwrap();
    let bounds = b.capture.display_bounds(1).unwrap();
    eprintln!("capture e2e: display 1 is {bounds:?}, grabbing");
    let plan = privacy::plan_capture(&CaptureScope::FullScreen { display: 1 }, bounds, &[]).unwrap();
    let f = b.capture.grab(1, &plan).unwrap();
    eprintln!("capture e2e: frame {}x{}", f.width, f.height);
    assert_eq!(&f.jpeg[..2], &[0xFF, 0xD8]);
    assert_eq!(f.owner, None);
    assert!(f.width as f64 <= bounds[2] && f.width <= 1920 && f.height > 0);
}

#[test]
fn the_hooks_see_the_users_escape_twice_and_ignore_the_agents() {
    if !enabled() {
        return;
    }
    use windows::Win32::UI::Input::KeyboardAndMouse::{
        INPUT, INPUT_0, INPUT_KEYBOARD, KEYBD_EVENT_FLAGS, KEYBDINPUT, KEYEVENTF_KEYUP, SendInput, VK_ESCAPE,
    };
    let monitor = win::monitor::Monitor::start().unwrap();
    let esc = |extra: usize| {
        let key = |flags| INPUT {
            r#type: INPUT_KEYBOARD,
            Anonymous: INPUT_0 {
                ki: KEYBDINPUT {
                    wVk: VK_ESCAPE,
                    wScan: 0,
                    dwFlags: flags,
                    time: 0,
                    dwExtraInfo: extra,
                },
            },
        };
        let inputs = [key(KEYBD_EVENT_FLAGS(0)), key(KEYEVENTF_KEYUP)];
        // SAFETY: two initialized keyboard records.
        unsafe { SendInput(&inputs, size_of::<INPUT>() as i32) };
        std::thread::sleep(Duration::from_millis(50));
    };
    // The agent's own Esc (tagged) twice: ignored.
    esc(freefall_windows::keys::EXTRA_INFO);
    esc(freefall_windows::keys::EXTRA_INFO);
    std::thread::sleep(Duration::from_millis(200));
    let mut a = InputArbiter::new();
    let decisions: Vec<Decision> = monitor.drain().into_iter().map(|e| a.observe(e, true)).collect();
    assert!(!decisions.is_empty(), "the hooks saw nothing");
    assert!(decisions.iter().all(|d| *d == Decision::Ignore), "{decisions:?}");
    // The same keys untagged (as if the user pressed them): Esc twice stops everything.
    esc(0);
    esc(0);
    std::thread::sleep(Duration::from_millis(200));
    let decisions: Vec<Decision> = monitor.drain().into_iter().map(|e| a.observe(e, true)).collect();
    assert!(decisions.contains(&Decision::KillAll), "{decisions:?}");
}

/// Drive mode is not reachable from the binary yet (runner.rs refuses it);
/// this drives the real input backend directly on the runner's desktop.
#[test]
fn drive_holds_are_tracked_released_and_kept_on_the_target() {
    if !enabled() {
        return;
    }
    use freefall_client_core::plan::PlannedEvent;
    use windows::Win32::UI::Input::KeyboardAndMouse::GetAsyncKeyState;
    win::init().unwrap();
    let fx = fixture();
    let deadline = Instant::now() + Duration::from_secs(10);
    let target = loop {
        match win::find_target("freefall-fixture") {
            Ok(t) => break t,
            Err(e) if Instant::now() > deadline => panic!("{e}"),
            Err(_) => std::thread::sleep(Duration::from_millis(100)),
        }
    };
    assert_eq!(target.pid, fx.pid);
    let mut b = win::backends(Some(target), false).unwrap();
    // SAFETY: reads key state only.
    let lshift_down = || unsafe { GetAsyncKeyState(0xA0) } < 0;

    // Full screen drive: hold shift, then a second post is not blocked by
    // the agent's own shift (the modifier guard leaves it out).
    let hold = [PlannedEvent::KeyDown { key: "shift".into() }];
    assert_eq!(b.input.post(&hold, Mode::Drive, None).unwrap(), "hid-events");
    assert!(lshift_down());
    assert_eq!(b.input.held(), ["shift"]);
    assert!(
        b.input
            .post(&[PlannedEvent::Sleep { ms: 1 }], Mode::Drive, None)
            .is_ok(),
        "own hold is not the user's"
    );
    // Esc twice, takeover and exit all go through release_all.
    assert_eq!(b.input.release_all().unwrap(), ["shift"]);
    assert!(!lshift_down(), "shift is up again");
    assert!(b.input.held().is_empty());

    // Private mode drive: a point far outside the fixture's window is refused
    // before anything is sent (the fixture sits at 120,120, 440x200).
    let away = [
        PlannedEvent::MouseMove { x: 5.0, y: 5.0 },
        PlannedEvent::MouseDown {
            button: freefall_client_core::lines::Button::Left,
        },
    ];
    assert!(
        b.input
            .post(&away, Mode::Drive, Some(target))
            .unwrap_err()
            .contains("off_target_window")
    );
    assert!(b.input.held().is_empty(), "nothing went down");
}

// ---------------------------------------------------------------------------
// Drive safety gates on the real desktop.
//
// The TODO(drive) list in `clients/core/src/runner.rs` names what must hold
// before a real `--mode drive` run: held keys let go on Esc twice, takeover,
// a cut-short SendInput and exit; takeover firing while a batch runs; drive
// points and keys refused outside the target in Private mode. The fake and
// pure tests cover those paths on any OS; the tests below run the same paths
// end to end with a real `Client`, the real low-level hooks (`Monitor`) and
// the real `WinInput` on the runner's desktop. The brain end is scripted in
// memory, so no Python brain or API key is involved and the test picks the
// moment user input arrives.
// ---------------------------------------------------------------------------

const WIRE_T: Duration = Duration::from_millis(500);

/// A scripted brain on the other end of an in-memory transport.
struct WireBrain(MemTransport);

impl WireBrain {
    fn say(&mut self, kind: &str, data: Value) {
        let env = json!({"type": kind, "id": "evt_b", "session": "s_1", "ts": 1.0, "data": data});
        self.0.send_text(env.to_string()).unwrap();
    }

    fn next(&mut self, timeout: Duration) -> Option<(String, Value)> {
        match self.0.recv(timeout).expect("brain recv") {
            None => None,
            Some(Incoming::Closed) => panic!("the client closed the session"),
            Some(Incoming::Binary(_)) => Some(("media".into(), Value::Null)),
            Some(Incoming::Text(t)) => {
                let v: Value = serde_json::from_str(&t).unwrap();
                Some((v["type"].as_str().unwrap_or_default().to_string(), v["data"].clone()))
            }
        }
    }

    /// The next text message of `kind`, skipping media frames and anything else.
    fn until(&mut self, kind: &str, timeout: Duration) -> Value {
        let deadline = Instant::now() + timeout;
        loop {
            let left = deadline.saturating_duration_since(Instant::now());
            assert!(!left.is_zero(), "the client never sent {kind}");
            if let Some((k, d)) = self.next(left)
                && k == kind
            {
                return d;
            }
        }
    }

    fn drain(&mut self) {
        while self.next(Duration::from_millis(40)).is_some() {}
    }
}

fn drive_cmds(cmds: &[(&str, &str)]) -> Value {
    let cmds: Vec<Value> = cmds
        .iter()
        .map(|(id, line)| json!({"cmd_id": id, "line": line, "frame_seq": 1, "mode": "drive"}))
        .collect();
    json!({ "cmds": cmds })
}

/// A Drive session with `drive_consent` on real backends and a scripted brain
/// in memory. The caller captures once (seq 1) before sending commands.
fn drive_wire_session(backends: Backends, scope: CaptureScope) -> (Client<MemTransport>, WireBrain) {
    let (client_end, brain_end) = mem_pair();
    let mut brain = WireBrain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "freefall/0.2"}));
    let mut cfg = ClientConfig::new(CLIENT_NAME);
    cfg.mode = Mode::Drive;
    cfg.drive_consent = true;
    cfg.scope = scope;
    let mut c = Client::new(cfg, client_end, backends);
    c.start(Duration::from_secs(5)).unwrap();
    let _ = brain.until("session.create", WIRE_T);
    (c, brain)
}

/// Installs the real low-level hooks on a running session, discarding anything
/// that happened before the test deliberately injects user input.
fn attach_user_monitor(c: &mut Client<MemTransport>) {
    let monitor = win::monitor::Monitor::start().unwrap();
    let _ = monitor.drain();
    c.set_user_monitor(Box::new(move || monitor.drain()));
}

/// One keyboard record without the agent's tag: this is what the user's own
/// press looks like to the low-level hook.
fn send_user_key(vk: u16, up: bool) {
    use windows::Win32::UI::Input::KeyboardAndMouse::{
        INPUT, INPUT_0, INPUT_KEYBOARD, KEYBD_EVENT_FLAGS, KEYBDINPUT, KEYEVENTF_KEYUP, SendInput, VIRTUAL_KEY,
    };
    let input = INPUT {
        r#type: INPUT_KEYBOARD,
        Anonymous: INPUT_0 {
            ki: KEYBDINPUT {
                wVk: VIRTUAL_KEY(vk),
                wScan: 0,
                dwFlags: if up { KEYEVENTF_KEYUP } else { KEYBD_EVENT_FLAGS(0) },
                time: 0,
                dwExtraInfo: 0,
            },
        },
    };
    // SAFETY: one initialized keyboard record.
    let sent = unsafe { SendInput(&[input], size_of::<INPUT>() as i32) };
    assert_eq!(sent, 1, "SendInput accepted {sent} of 1");
}

fn key_is_down(vk: i32) -> bool {
    // SAFETY: reads key state only.
    unsafe { (GetAsyncKeyState(vk) as i16) < 0 }
}

/// The user holds Shift: Drive refuses before posting anything.
#[test]
fn drive_modifier_guard_refuses_while_a_user_holds_a_modifier() {
    if !enabled() {
        return;
    }
    win::init().unwrap();
    let mut b = win::backends(None, false).unwrap();
    send_user_key(0xA0, false); // left shift, untagged
    struct ReleaseOnDrop;
    impl Drop for ReleaseOnDrop {
        fn drop(&mut self) {
            send_user_key(0xA0, true);
        }
    }
    let release = ReleaseOnDrop;
    std::thread::sleep(Duration::from_millis(80));
    assert!(key_is_down(0xA0), "the user's left shift is down");
    let cursor = || {
        let mut p = windows::Win32::Foundation::POINT::default();
        // SAFETY: plain query.
        unsafe { windows::Win32::UI::WindowsAndMessaging::GetCursorPos(&mut p) }.unwrap();
        (p.x, p.y)
    };
    let before = cursor();
    let err = b
        .input
        .post(
            &[freefall_client_core::plan::PlannedEvent::MouseMove { x: 50.0, y: 50.0 }],
            Mode::Drive,
            None,
        )
        .unwrap_err();
    assert!(
        err.contains("release Shift, Ctrl, Alt and Win before Freefall types"),
        "{err}"
    );
    assert_eq!(cursor(), before, "the pointer did not move: nothing was sent");
    drop(release);
    std::thread::sleep(Duration::from_millis(60));
    assert!(!key_is_down(0xA0), "the test let go of shift");
}

/// Esc twice through the real hooks lets go of the key the agent holds; the
/// rest of the batch never runs.
#[test]
fn drive_esc_twice_releases_a_held_key_on_the_desktop() {
    if !enabled() {
        return;
    }
    win::init().unwrap();
    let backends = win::backends(None, false).unwrap();
    let (mut c, mut brain) = drive_wire_session(backends, CaptureScope::FullScreen { display: 1 });
    assert!(c.capture_once().unwrap(), "first frame: {:?}", c.log);
    brain.drain();
    brain.say(
        "computer.commands",
        drive_cmds(&[("c1", "hold shift"), ("c2", "wait 5000"), ("c3", "press a")]),
    );
    c.pump(WIRE_T).unwrap();
    let results = brain.until("computer.command.results", WIRE_T)["results"].clone();
    assert_eq!(results[0]["ok"], json!(true), "{results:?}");
    assert!(key_is_down(0xA0), "the agent holds left shift");

    // The hooks start now, so only input from here on counts; then the user
    // presses Esc twice, untagged, through the real low-level hooks.
    attach_user_monitor(&mut c);
    std::thread::sleep(Duration::from_millis(40));
    send_user_key(0x1B, false);
    std::thread::sleep(Duration::from_millis(50));
    send_user_key(0x1B, true);
    std::thread::sleep(Duration::from_millis(20));
    send_user_key(0x1B, false);
    std::thread::sleep(Duration::from_millis(50));
    send_user_key(0x1B, true);
    std::thread::sleep(Duration::from_millis(80));
    assert_eq!(c.poll_user().unwrap(), Decision::KillAll);
    assert!(c.stopped());
    assert!(!key_is_down(0xA0), "left shift is up again after Esc twice");

    let nack = brain.until("computer.input.nack", WIRE_T);
    assert_eq!(nack["scope"], json!("user-input"), "{nack}");
    assert_eq!(nack["released"], json!(["shift"]), "{nack}");
    assert_eq!(nack["cmd_ids"], json!(["c2", "c3"]), "{nack}");
    let c3 = c.results.iter().find(|r| r.cmd_id == "c3").unwrap();
    assert_eq!(c3.error.as_deref(), Some("bad_command: interrupted by the user"));
}

/// User takeover while the agent holds a mouse button: the button comes up,
/// the rest of the batch is skipped and the session goes on.
#[test]
fn drive_takeover_lets_go_of_a_held_mouse_button_on_the_desktop() {
    if !enabled() {
        return;
    }
    use windows::Win32::UI::WindowsAndMessaging::SetCursorPos;
    win::init().unwrap();
    let backends = win::backends(None, false).unwrap();
    let (mut c, mut brain) = drive_wire_session(backends, CaptureScope::FullScreen { display: 1 });
    assert!(c.capture_once().unwrap(), "first frame: {:?}", c.log);
    brain.drain();
    // The button goes down where the pointer is: park it on empty desktop first.
    // SAFETY: plain cursor move; put back before the test ends.
    unsafe { SetCursorPos(5, 5) }.unwrap();
    std::thread::sleep(Duration::from_millis(40));
    brain.say(
        "computer.commands",
        drive_cmds(&[("c1", "hold mouse"), ("c2", "wait 5000"), ("c3", "press b")]),
    );
    c.pump(WIRE_T).unwrap();
    let results = brain.until("computer.command.results", WIRE_T)["results"].clone();
    assert_eq!(results[0]["ok"], json!(true), "{results:?}");
    assert!(key_is_down(0x01), "the agent holds the left mouse button");

    // Any user key press takes over; F24 has no side effect on the desktop.
    attach_user_monitor(&mut c);
    std::thread::sleep(Duration::from_millis(40));
    send_user_key(0x87, false);
    std::thread::sleep(Duration::from_millis(30));
    send_user_key(0x87, true);
    std::thread::sleep(Duration::from_millis(80));
    assert_eq!(c.poll_user().unwrap(), Decision::Interrupt);
    assert!(!key_is_down(0x01), "the left mouse button is up again");
    assert!(!c.stopped(), "takeover does not stop the session");

    let nack = brain.until("computer.input.nack", WIRE_T);
    assert_eq!(nack["scope"], json!("user-input"), "{nack}");
    assert_eq!(nack["released"], json!(["mouse_left"]), "{nack}");
    let c3 = c.results.iter().find(|r| r.cmd_id == "c3").unwrap();
    assert_eq!(c3.error.as_deref(), Some("bad_command: interrupted by the user"));
    // SAFETY: plain cursor move.
    let _ = unsafe { SetCursorPos(600, 400) };
}

/// A client dropped while the agent holds a key leaves no key down.
#[test]
fn drive_drop_releases_a_held_key_on_the_desktop() {
    if !enabled() {
        return;
    }
    win::init().unwrap();
    let backends = win::backends(None, false).unwrap();
    let (mut c, mut brain) = drive_wire_session(backends, CaptureScope::FullScreen { display: 1 });
    assert!(c.capture_once().unwrap(), "first frame: {:?}", c.log);
    brain.drain();
    brain.say("computer.commands", drive_cmds(&[("c1", "hold control")]));
    c.pump(WIRE_T).unwrap();
    let results = brain.until("computer.command.results", WIRE_T)["results"].clone();
    assert_eq!(results[0]["ok"], json!(true), "{results:?}");
    assert!(key_is_down(0xA2), "the agent holds left ctrl");
    drop(c);
    assert!(!key_is_down(0xA2), "left ctrl is up again after the client is dropped");
}

/// Private-mode Drive: once the bound target is gone, a drive point is
/// refused before anything is sent and keys need the target in front.
#[test]
fn drive_private_mode_refuses_off_target_points_and_keys() {
    if !enabled() {
        return;
    }
    use windows::Win32::Foundation::POINT;
    use windows::Win32::UI::WindowsAndMessaging::{
        FindWindowW, GetCursorPos, GetForegroundWindow, GetShellWindow, GetWindowThreadProcessId, SW_HIDE, SW_SHOW,
        SetForegroundWindow, ShowWindow,
    };
    use windows::core::w;
    win::init().unwrap();
    let fx = fixture();
    let deadline = Instant::now() + Duration::from_secs(10);
    let target = loop {
        match win::find_target("freefall-fixture") {
            Ok(t) => break t,
            Err(e) if Instant::now() > deadline => panic!("{e}"),
            Err(_) => std::thread::sleep(Duration::from_millis(100)),
        }
    };
    assert_eq!(target.pid, fx.pid);
    let backends = win::backends(Some(target), false).unwrap();
    let scope = CaptureScope::Private {
        display: 1,
        binding: target,
        name: "freefall-fixture".into(),
    };
    let (mut c, mut brain) = drive_wire_session(backends, scope);
    assert!(c.capture_once().unwrap(), "first private frame: {:?}", c.log);
    brain.drain();
    // The frame is bound to the fixture; now hide it, so the captured point is
    // no longer on the target and the target is no longer in front.
    let hwnd = unsafe { FindWindowW(None, w!("Freefall Fixture")) }.expect("the fixture window");
    let _ = unsafe { ShowWindow(hwnd, SW_HIDE) };
    std::thread::sleep(Duration::from_millis(120));
    let foreground_pid = || {
        let mut pid = 0u32;
        // SAFETY: plain queries; a null foreground window leaves pid 0.
        unsafe { GetWindowThreadProcessId(GetForegroundWindow(), Some(&mut pid)) };
        pid
    };
    if foreground_pid() == target.pid {
        // A hidden window may stay the reported foreground window: hand the
        // foreground to the shell. Sending Alt releases the foreground lock
        // for this process, as an Alt+Tab by the user would.
        send_user_key(0x12, false);
        let _ = unsafe { SetForegroundWindow(GetShellWindow()) };
        send_user_key(0x12, true);
        std::thread::sleep(Duration::from_millis(150));
    }
    assert_ne!(foreground_pid(), target.pid, "the hidden fixture is no longer in front");
    let cursor = || {
        let mut p = POINT::default();
        // SAFETY: plain query.
        unsafe { GetCursorPos(&mut p) }.unwrap();
        (p.x, p.y)
    };
    let before = cursor();
    brain.say(
        "computer.commands",
        drive_cmds(&[("c1", "click 5 5"), ("c2", "press a")]),
    );
    c.pump(WIRE_T).unwrap();
    let results = brain.until("computer.command.results", WIRE_T)["results"]
        .as_array()
        .cloned()
        .unwrap();
    let _ = unsafe { ShowWindow(hwnd, SW_SHOW) };
    assert_eq!(results.len(), 2, "{results:?}");
    assert_eq!(results[0]["ok"], json!(false), "{results:?}");
    assert!(
        results[0]["error"]
            .as_str()
            .is_some_and(|e| e.contains("off_target_window")),
        "an off-target point is refused before posting: {results:?}"
    );
    assert_eq!(results[1]["ok"], json!(false), "{results:?}");
    assert!(
        results[1]["error"].as_str().is_some_and(|e| e.contains("not in front")),
        "keys need the target in front: {results:?}"
    );
    assert_eq!(cursor(), before, "the pointer did not move");
    assert!(!key_is_down(0x01), "no mouse button went down");
}
