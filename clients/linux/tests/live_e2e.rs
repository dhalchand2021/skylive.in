//! A Live session of the Linux client against the real Python brain with its
//! offline scripted Live model (`fake:fixture`), over a loopback WebSocket.
//! Fake OS backends and a synthetic microphone: nothing on this machine is
//! captured, heard or touched, and no key or network is used.
//!
//! Runs when FREEFALL_PYTHON points at a Python with the brain installed
//! (`make test-clients` sets it); skipped otherwise.

use std::cell::Cell;
use std::io::{BufRead, BufReader};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::rc::Rc;
use std::time::{Duration, Instant};

use freefall_client_core::fakes;
use freefall_client_core::privacy::{AxNode, CaptureScope, TargetBinding};
use freefall_client_core::protocol::Mode;
use freefall_client_core::safety::{UserEvent, UserEventKind};
use freefall_client_core::transport::WsTransport;
use freefall_client_core::{Client, ClientConfig};
use freefall_linux::audio::SyntheticMic;
use freefall_linux::live::{LiveTimings, run_live};

const APP: TargetBinding = TargetBinding {
    pid: 4242,
    start_time: 1,
};

struct FakeBrain {
    child: Child,
    url: String,
}

impl Drop for FakeBrain {
    fn drop(&mut self) {
        drop(self.child.stdin.take()); // the script exits when stdin closes
        let deadline = Instant::now() + Duration::from_secs(3);
        while Instant::now() < deadline {
            if let Ok(Some(_)) = self.child.try_wait() {
                return;
            }
            std::thread::sleep(Duration::from_millis(20));
        }
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

fn brain() -> Option<FakeBrain> {
    let Ok(python) = std::env::var("FREEFALL_PYTHON") else {
        eprintln!("skipped: set FREEFALL_PYTHON to a Python with the brain installed");
        return None;
    };
    let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..").join("..");
    let data = root.join(".scratch/fake-brain-live");
    std::fs::create_dir_all(&data).unwrap();
    let mut child = Command::new(python)
        .arg(root.join("clients/scripts/fake_brain.py"))
        .arg("--live-provider")
        .arg("fake:fixture")
        .arg("--data-dir")
        .arg(&data)
        .current_dir(&root)
        .env_remove("OPENAI_API_KEY")
        .env_remove("ANTHROPIC_API_KEY")
        .env_remove("GEMINI_API_KEY")
        .env_remove("OPENROUTER_API_KEY")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit())
        .spawn()
        .expect("start the fake brain");
    // Guard the child at once, then read its port on a thread with a deadline.
    let stdout = child.stdout.take().unwrap();
    let mut brain = FakeBrain {
        child,
        url: String::new(),
    };
    let (tx, rx) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        let mut line = String::new();
        let _ = BufReader::new(stdout).read_line(&mut line);
        let _ = tx.send(line);
    });
    let line = rx
        .recv_timeout(Duration::from_secs(30))
        .expect("the fake brain printed no port in 30 s");
    let port = line
        .trim()
        .strip_prefix("PORT ")
        .unwrap_or_else(|| panic!("fake brain said {line:?}"));
    brain.url = format!("ws://127.0.0.1:{port}/v1/session");
    Some(brain)
}

fn node(role: &str, title: &str, rect: [i64; 4]) -> AxNode {
    AxNode {
        role: role.into(),
        title: Some(title.into()),
        enabled: true,
        owner: Some(APP),
        rect,
        ..Default::default()
    }
}

#[test]
fn linux_live_fake_brain_hears_watches_and_stops() {
    let Some(b) = brain() else { return };
    let (backends, h) = fakes::backends(Some(APP));
    h.tree
        .borrow_mut()
        .push(node("field", "search field", [540, 100, 300, 40]));
    h.tree
        .borrow_mut()
        .push(node("button", "second result", [540, 300, 300, 40]));
    let mut cfg = ClientConfig::new("freefall-linux/0.1");
    cfg.live = true;
    cfg.mode = Mode::DryRun;
    cfg.scope = CaptureScope::Private {
        display: 1,
        binding: APP,
        name: "FixtureApp".into(),
    };
    let t = WsTransport::connect(&b.url, Duration::from_secs(5)).unwrap();
    let mut c = Client::new(cfg, t, backends);

    // The user stops (Esc twice, the shortcut's path) once both utterances were
    // heard and a scripted action ran.
    let heard = Rc::new(Cell::new(0u32));
    let acted = Rc::new(Cell::new(false));
    let (seen, did) = (heard.clone(), acted.clone());
    let started = Instant::now();
    c.set_user_monitor(Box::new(move || {
        if (seen.get() >= 2 && did.get()) || started.elapsed() > Duration::from_secs(25) {
            let esc = UserEvent {
                kind: UserEventKind::KeyDown { escape: true },
                tag: 0,
                t: 1.0,
            };
            return vec![esc, esc];
        }
        Vec::new()
    }));
    c.start(Duration::from_secs(5)).unwrap();

    let mut lines = Vec::new();
    let (counter, ran) = (heard.clone(), acted.clone());
    let result = run_live(
        &mut c,
        Some("fake:fixture".into()),
        || Ok(Box::new(SyntheticMic::utterances(300, 400, 2))),
        LiveTimings::default(),
        |l| {
            if l.starts_with("live.transcript user final:") {
                counter.set(counter.get() + 1);
            }
            if l.starts_with("c_") && l.contains(" ok=") {
                ran.set(true);
            }
            lines.push(l);
        },
    );
    assert!(result.is_ok(), "{result:?} {lines:?}");
    assert!(
        started.elapsed() < Duration::from_secs(25),
        "the stop ended it in time: {lines:?}"
    );
    assert!(lines.contains(&"live.state on".to_string()), "{lines:?}");
    let user: Vec<_> = lines
        .iter()
        .filter(|l| l.starts_with("live.transcript user final:"))
        .collect();
    assert_eq!(user.len(), 2, "both synthetic utterances were heard: {lines:?}");
    assert!(lines.iter().any(|l| l == "live.activity user active"), "{lines:?}");
    assert!(lines.iter().any(|l| l == "live.activity user inactive"), "{lines:?}");
    assert!(
        lines.iter().any(|l| l.starts_with("c_") && l.contains(" ok=")),
        "a scripted action reached the command path: {lines:?}"
    );
    assert!(lines.contains(&"stopped".to_string()), "{lines:?}");
    assert!(h.posted.borrow().is_empty(), "dry-run posts nothing");
}
