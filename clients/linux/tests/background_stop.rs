//! Linux stop events must reach the Background command queue even while it
//! waits. Only the monitor and session are real: fake OS, in-memory brain.

use std::time::Duration;

use freefall_client_core::privacy::CaptureScope;
use freefall_client_core::protocol::Mode;
use freefall_client_core::runner::FAKE_TARGET;
use freefall_client_core::transport::{Transport, mem_pair};
use freefall_client_core::{Client, ClientConfig, fakes};
use freefall_linux::monitor::{ChannelMonitor, Signal};
use freefall_linux::{CLIENT_NAME, user_monitor};
use serde_json::json;

fn check_stop(monitor: ChannelMonitor, stop: impl FnOnce()) {
    let (transport, mut brain) = mem_pair();
    let (backends, handles) = fakes::backends(Some(FAKE_TARGET));
    let mut cfg = ClientConfig::new(CLIENT_NAME);
    cfg.mode = Mode::Background;
    cfg.scope = CaptureScope::Private {
        display: 1,
        binding: FAKE_TARGET,
        name: "Fixture".into(),
    };
    let mut client = Client::new(cfg, transport, backends);
    client.set_user_monitor(user_monitor(monitor));
    let mut send = |kind, data| {
        let event = json!({"type": kind, "id": "evt_b", "session": "s_1", "ts": 1.0, "data": data});
        brain.send_text(event.to_string()).unwrap();
    };
    send("session.created", json!({"session": "s_1", "brain": "freefall/0.2"}));
    client.start(Duration::from_secs(1)).unwrap();
    assert!(client.capture_once().unwrap());

    let cmd = |id, line| json!({"cmd_id": id, "line": line, "mode": "background", "frame_seq": 1});
    let click = |id| cmd(id, "click 10 10");
    send(
        "computer.commands",
        json!({"cmds": [click("before"), cmd("wait", "wait 5000"), click("queued")]}),
    );
    client.pump(Duration::ZERO).unwrap();
    assert_eq!(client.results.len(), 1);
    assert!(client.results[0].ok);
    let posted = handles.posted.borrow().len();
    assert!(posted > 0, "the same click works before the stop");

    stop();
    // No new brain event, explicit poll_user call or sleep to finish the wait.
    client.pump(Duration::ZERO).unwrap();
    assert!(client.stopped());
    assert_eq!(
        client.results.len(),
        3,
        "the wait and everything behind it finished now"
    );
    send("computer.commands", json!({"cmds": [click("later")]}));
    client.pump(Duration::ZERO).unwrap();
    let refused: Vec<_> = client.results[1..].iter().map(|r| (r.cmd_id.as_str(), r.ok)).collect();
    assert_eq!(refused, [("wait", false), ("queued", false), ("later", false)]);
    assert_eq!(handles.posted.borrow().len(), posted);
}

#[test]
fn losing_the_monitor_cancels_waiting_and_later_commands() {
    let (monitor, tx) = ChannelMonitor::new();
    check_stop(monitor, || drop(tx));
}

#[test]
fn the_stop_shortcut_cancels_waiting_and_later_commands() {
    let (monitor, tx) = ChannelMonitor::new();
    // Keep the sender alive: a disconnect must not make this case pass.
    check_stop(monitor, || tx.send(Signal::Stop).unwrap());
}
