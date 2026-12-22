//! The runner's own path, against a real loopback brain: a Private session
//! must capture the display the target app is on, not the first one.

use std::net::TcpListener;
use std::sync::mpsc;
use std::thread;

use freefall_client_core::backend::{Capture, Frame};
use freefall_client_core::fakes;
use freefall_client_core::privacy::{CapturePlan, TargetBinding, WindowInfo};
use freefall_client_core::protocol::DisplayInfo;
use freefall_client_core::protocol::Mode;
use freefall_client_core::runner::{Args, RunHooks, run_with_output};
use tungstenite::Message;

const TARGET: TargetBinding = TargetBinding {
    pid: 4242,
    start_time: 1,
};

/// Two monitors side by side, with the target's window on the second.
struct TwoDisplays {
    inner: fakes::FakeCapture,
}

impl TwoDisplays {
    fn bounds(id: u32) -> Option<[f64; 4]> {
        match id {
            1 => Some([0.0, 0.0, 1280.0, 800.0]),
            2 => Some([1280.0, 0.0, 1280.0, 800.0]),
            _ => None,
        }
    }
}

impl Capture for TwoDisplays {
    fn displays(&self) -> Vec<DisplayInfo> {
        (1..=2)
            .filter_map(|id| {
                let b = Self::bounds(id)?;
                Some(DisplayInfo {
                    id,
                    width_pt: b[2],
                    height_pt: b[3],
                    scale: 1.0,
                    origin: [b[0], b[1]],
                })
            })
            .collect()
    }
    fn display_bounds(&self, display: u32) -> Option<[f64; 4]> {
        Self::bounds(display)
    }
    fn windows(&self) -> Vec<WindowInfo> {
        vec![WindowInfo {
            owner: TARGET,
            rect: [1300.0, 50.0, 400.0, 300.0],
            on_screen: true,
        }]
    }
    fn grab(&mut self, display: u32, plan: &CapturePlan) -> Result<Frame, String> {
        self.inner.grab(display, plan)
    }
}

/// A brain that answers session.create and reports the display of the first
/// frame's meta, then closes.
fn brain(listener: TcpListener) -> mpsc::Receiver<Option<u32>> {
    let (tx, rx) = mpsc::channel();
    thread::spawn(move || {
        let (stream, _) = listener.accept().unwrap();
        let mut ws = tungstenite::accept(stream).unwrap();
        let mut display = None;
        loop {
            let msg = match ws.read() {
                Ok(m) => m,
                Err(_) => break,
            };
            let text = match msg {
                Message::Text(t) => t.as_str().to_string(),
                Message::Close(_) => break,
                _ => continue,
            };
            let v: serde_json::Value = serde_json::from_str(&text).unwrap();
            match v["type"].as_str().unwrap_or_default() {
                "session.create" => {
                    let created = serde_json::json!({
                        "type": "session.created", "id": "evt_1", "session": "s_1", "ts": 1.0,
                        "data": {"session": "s_1", "brain": "test"},
                    });
                    ws.send(Message::text(created.to_string())).unwrap();
                }
                "media.frame.meta" => {
                    display = v["data"]["display"].as_u64().map(|d| d as u32);
                    break;
                }
                _ => {}
            }
        }
        let _ = ws.close(None);
        let _ = tx.send(display);
    });
    rx
}

#[test]
fn a_private_session_captures_the_display_the_target_is_on() {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    let display = brain(listener);

    let (mut backends, _h) = fakes::backends(Some(TARGET));
    backends.capture = Box::new(TwoDisplays {
        inner: fakes::FakeCapture {
            owner: Some(TARGET),
            ..Default::default()
        },
    });
    let args = Args {
        brain: format!("ws://127.0.0.1:{port}/v1/session"),
        // A request is what makes the run send a frame; a bare run is only a
        // connection check and never captures.
        text: Some("show me a dry run".into()),
        mode: Mode::DryRun,
        private: Some("FixtureApp".into()),
        fake: true,
        seconds: 5,
        yes: false,
    };
    let hooks = RunHooks {
        target: TARGET,
        user_events: Box::new(Vec::new),
        consent: None,
        owner_token: None,
    };
    let _ = run_with_output("freefall-linux/0.2", &args, backends, hooks, |_| {});
    assert_eq!(
        display.recv().unwrap(),
        Some(2),
        "the target is on the second monitor, so that is the display to capture"
    );
}
