//! A whole client session against a scripted brain in memory, with the fake
//! OS backends. Nothing on this machine is captured or touched.

use std::time::Duration;

use freefall_client_core::fakes::{self, FakeHandles};
use freefall_client_core::media;
use freefall_client_core::privacy::{AxNode, CaptureScope, TargetBinding};
use freefall_client_core::protocol::*;
use freefall_client_core::safety::{ConfirmPolicy, Decision, UserEvent, UserEventKind};
use freefall_client_core::transport::{Incoming, MemTransport, Transport, mem_pair};
use freefall_client_core::{Client, ClientConfig};
use serde_json::{Value, json};

const APP: TargetBinding = TargetBinding { pid: 4242, start_time: 1 };
const T: Duration = Duration::from_millis(200);

struct Brain(MemTransport);

impl Brain {
    fn say(&mut self, kind: &str, data: Value) {
        let env = json!({"type": kind, "id": "evt_b", "session": "s_1", "ts": 1.0, "data": data});
        self.0.send_text(env.to_string()).unwrap();
    }
    /// The next text event from the client (binary frames are returned as `media`).
    fn next(&mut self) -> (String, Value) {
        match self.0.recv(T).unwrap().expect("client sent nothing") {
            Incoming::Text(t) => {
                let v: Value = serde_json::from_str(&t).unwrap();
                (v["type"].as_str().unwrap().to_string(), v["data"].clone())
            }
            Incoming::Binary(b) => {
                let (kind, _, seq, _) = media::decode(&b).unwrap();
                ("media".into(), json!({"kind": kind as u8, "seq": seq}))
            }
            Incoming::Closed => panic!("closed"),
        }
    }
    fn expect(&mut self, kind: &str) -> Value {
        let (k, d) = self.next();
        assert_eq!(k, kind, "{d}");
        d
    }
    fn idle(&mut self) -> bool {
        self.0.recv(Duration::from_millis(20)).unwrap().is_none()
    }
}

fn session(mode: Mode, private: bool) -> (Client<MemTransport>, Brain, FakeHandles) {
    let (client_end, brain_end) = mem_pair();
    let (backends, handles) = fakes::backends(private.then_some(APP));
    let mut cfg = ClientConfig::new("freefall-test/0.1");
    cfg.mode = mode;
    if private {
        cfg.scope = CaptureScope::Private { display: 1, binding: APP, name: "FixtureApp".into() };
    }
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "freefall/0.2"}));
    let mut c = Client::new(cfg, client_end, backends);
    c.start(Duration::from_secs(1)).unwrap();
    let create = brain.expect("session.create");
    assert_eq!(create["mode"], json!(mode.as_str()));
    (c, brain, handles)
}

fn command(brain: &mut Brain, c: &mut Client<MemTransport>, cmds: Value) -> Vec<Value> {
    brain.say("computer.commands", json!({ "cmds": cmds }));
    c.pump(T).unwrap();
    brain.expect("computer.command.results")["results"].as_array().unwrap().clone()
}

fn button(title: &str, rect: [i64; 4], enabled: bool) -> AxNode {
    AxNode { role: "button".into(), title: Some(title.into()), enabled, owner: Some(APP), rect, ..Default::default() }
}

#[test]
fn full_screen_dry_run_plans_and_posts_nothing() {
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    assert!(c.capture_once().unwrap());
    assert_eq!(brain.expect("media")["seq"], json!(1));
    let meta = brain.expect("media.frame.meta");
    assert_eq!((meta["width"].clone(), meta.get("region")), (json!(1280), None));
    assert!(brain.idle(), "no element table without a bound target");
    let r = command(&mut brain, &mut c, json!([
        {"cmd_id": "c1", "line": "click 640 360", "frame_seq": 1, "mode": "dry-run"},
        {"cmd_id": "c2", "line": "type \"hello\"", "frame_seq": 1, "mode": "dry-run"},
        {"cmd_id": "c3", "line": "say \"hi\"", "frame_seq": 1, "mode": "dry-run"},
        {"cmd_id": "c4", "line": "click 640 360", "frame_seq": 99, "mode": "dry-run"},
        {"cmd_id": "c5", "line": "click 640 360", "frame_seq": 1, "mode": "drive"},
        {"cmd_id": "c6", "line": "press #1", "frame_seq": 1, "mode": "dry-run", "element": {"table": "t1", "n": 1}},
    ]));
    assert_eq!(r[0]["observed"]["via"], json!("dry-run"));
    assert_eq!(r[0]["observed"]["planned"], json!(["mouse_move 640.5 360.5", "mouse_down left", "mouse_up left"]));
    assert_eq!(r[1]["observed"]["planned"], json!(["unicode 5 chars"]));
    assert_eq!(r[2]["observed"]["via"], json!("noop"));
    assert_eq!(r[3]["error"], json!("no_frame_mapping"));
    assert!(r[4]["error"].as_str().unwrap().starts_with("bad_command: mode drive"));
    assert_eq!(r[5]["error"], json!("no_target_app"));
    assert!(h.posted.borrow().is_empty(), "dry-run never posts");
    assert!(h.ax_reads.borrow().is_empty(), "no app is read without a target");
}

#[test]
fn confirmations_are_denied_and_queries_never_read_other_apps() {
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    assert_eq!(c.cfg.confirm, ConfirmPolicy::Deny);
    brain.say("confirm.request", json!({"confirm_id": "k1", "cmd_id": "c1", "summary": "press return (send)", "countdown_s": 60}));
    c.pump(T).unwrap();
    assert_eq!(brain.expect("confirm.reply"), json!({"confirm_id": "k1", "approved": false}));
    brain.say("ax.query", json!({"query_id": "q1"}));
    c.pump(T).unwrap();
    assert_eq!(brain.expect("ax.result"), json!({"query_id": "q1", "app": null, "elements": []}));
    assert!(h.ax_reads.borrow().is_empty());
}

#[test]
fn private_background_session_acts_on_the_target_without_the_pointer() {
    let (mut c, mut brain, h) = session(Mode::Background, true);
    h.tree.borrow_mut().extend([button("Search", [600, 300, 80, 30], true), button("Later", [100, 100, 80, 30], false)]);
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    let meta = brain.expect("media.frame.meta");
    assert_eq!(meta["region"], json!([92.0, 92.0, 816.0, 516.0]));
    assert_eq!(meta["windows"], json!(1));
    let table = brain.expect("ax.elements");
    assert_eq!(table["table"], json!("t1"));
    assert_eq!(table["elements"][0]["title"], json!("Search"));
    assert_eq!(table["elements"][1]["enabled"], json!(false));
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    brain.expect("media.frame.meta");
    assert_eq!(brain.expect("ax.elements")["unchanged"], json!(true));

    let el = |n| json!({"table": "t1", "n": n});
    let r = command(&mut brain, &mut c, json!([
        {"cmd_id": "c1", "line": "press #1", "frame_seq": 2, "mode": "background", "element": el(1)},
        {"cmd_id": "c2", "line": "type #1 \"Jev\"", "frame_seq": 2, "mode": "background", "element": el(1)},
        {"cmd_id": "c3", "line": "press #2", "frame_seq": 2, "mode": "background", "element": el(2)},
        {"cmd_id": "c4", "line": "press #1", "frame_seq": 2, "mode": "background", "element": {"table": "t9", "n": 1}},
        {"cmd_id": "c5", "line": "click 10 10", "frame_seq": 2, "mode": "background"},
    ]));
    assert_eq!(r[0]["observed"]["via"], json!("ax-press"));
    assert_eq!(r[1]["observed"]["via"], json!("ax-insert"));
    assert_eq!(r[2]["error"], json!("element_disabled"));
    assert_eq!(r[3]["error"], json!("stale_target"));
    assert_eq!(r[4]["observed"]["via"], json!("pid-events"));
    assert_eq!(h.acted.borrow().len(), 2);
    assert!(h.posted.borrow().iter().all(|(m, _)| *m == Mode::Background));

    // The element moved: the old table no longer holds.
    h.tree.borrow_mut()[0].rect = [10, 10, 80, 30];
    let r = command(&mut brain, &mut c, json!([{"cmd_id": "c6", "line": "press #1", "frame_seq": 2, "mode": "background", "element": el(1)}]));
    assert_eq!(r[0]["error"], json!("stale_target"));
    // Queries answer with the target's elements only.
    brain.say("ax.query", json!({"query_id": "q1"}));
    c.pump(T).unwrap();
    let res = brain.expect("ax.result");
    assert_eq!(res["app"], json!("FixtureApp"));
    assert_eq!(res["elements"].as_array().unwrap().len(), 2);
    assert!(h.ax_reads.borrow().iter().all(|b| *b == APP));
}

#[test]
fn private_capture_stops_for_good_when_the_pid_is_reused() {
    let (mut c, mut brain, h) = session(Mode::DryRun, true);
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}
    h.alive.borrow_mut().insert(APP.pid, 999); // same pid, another process
    assert!(!c.capture_once().unwrap());
    h.alive.borrow_mut().insert(APP.pid, APP.start_time);
    assert!(!c.capture_once().unwrap(), "latched");
    assert!(brain.idle(), "nothing sent after the guard tripped");
    assert_eq!(*h.grabs.borrow(), 2);
    assert!(c.log.iter().any(|l| l.contains("pid was reused")));
}

#[test]
fn escape_twice_nacks_and_stops_every_later_command() {
    let (mut c, mut brain, h) = session(Mode::Background, true);
    c.capture_once().unwrap();
    while !brain.idle() {}
    let esc = |t| UserEvent { kind: UserEventKind::KeyDown { escape: true }, tag: 0, t };
    assert_eq!(c.on_user_event(esc(1.0)).unwrap(), Decision::Ignore);
    assert_eq!(c.on_user_event(esc(1.4)).unwrap(), Decision::KillAll);
    assert_eq!(brain.expect("computer.input.nack"), json!({"scope": "escape", "cmd_ids": [], "released": []}));
    assert!(c.stopped());
    let r = command(&mut brain, &mut c, json!([{"cmd_id": "c1", "line": "click 10 10", "frame_seq": 1, "mode": "background"}]));
    assert_eq!(r[0]["ok"], json!(false));
    assert!(h.posted.borrow().is_empty());
    assert!(!c.capture_once().unwrap());
}

#[test]
fn client_state_never_names_another_app() {
    let (mut c, mut brain, _) = session(Mode::DryRun, true);
    let other = TargetBinding { pid: 7, start_time: 7 };
    c.send_state(vec![], Point { x: 1.0, y: 2.0 }, Some(other)).unwrap();
    assert_eq!(brain.expect("client.state")["frontmost_app"], Value::Null);
    c.send_state(vec![], Point { x: 1.0, y: 2.0 }, Some(APP)).unwrap();
    assert_eq!(brain.expect("client.state")["frontmost_app"], json!("FixtureApp"));
}

#[test]
fn guide_refuses_actions_and_maps_points_shapes_and_element_hints_without_input() {
    let (mut c, mut brain, h) = session(Mode::Guide, true);
    h.tree.borrow_mut().push(button("Search", [600, 300, 80, 30], true));
    c.capture_once().unwrap();
    while !brain.idle() {}
    let reads = h.ax_reads.borrow().len();
    let lines = ["click 1 2", "move 1 2", "double 1 2", "drag 1 2 3 4", "scroll 1 2 0 1", "type \"hi\"", "press ctrl+a", "hold ctrl", "release ctrl", "press #1", "type #1 \"hi\"", "focus #1"];
    for (i, line) in lines.iter().enumerate() {
        let r = command(&mut brain, &mut c, json!([{"cmd_id": format!("act{i}"), "line": line, "mode": "guide", "frame_seq": 1}]));
        assert_eq!(r[0]["error"], json!("guide_mode_no_input"), "{line}");
    }
    assert_eq!(h.ax_reads.borrow().len(), reads, "Guide rejects actions before target lookup");
    let r = command(&mut brain, &mut c, json!([
        {"cmd_id":"p", "line":"point 640 400 \"Search\"", "mode":"guide", "frame_seq":1},
        {"cmd_id":"c", "line":"circle 640 400 20", "mode":"guide", "frame_seq":1},
        {"cmd_id":"a", "line":"arrow 0 0 100 100", "mode":"guide", "frame_seq":1},
        {"cmd_id":"h", "line":"highlight 1 1 100 100", "mode":"guide", "frame_seq":1},
        {"cmd_id":"e", "line":"point #1 \"Search\"", "mode":"guide", "element":{"table":"t1", "n":1}},
        {"cmd_id":"m", "line":"point 1 1", "mode":"drive", "frame_seq":1}
    ]));
    assert!(r[..5].iter().all(|r| r["ok"] == true), "{r:?}");
    assert_eq!(r[0]["observed"]["via"], "headless-guide");
    assert_eq!(r[0]["observed"]["mark"]["label"], "Search");
    let x = r[0]["observed"]["mark"]["point"][0].as_f64().unwrap();
    assert!((x - (92.0 + 640.5 * 816.0 / 1280.0)).abs() < 0.001);
    assert_eq!(r[4]["observed"]["mark"]["clip"], json!([[100.0,100.0,800.0,500.0]]));
    assert_eq!(r[5]["ok"], false);
    assert!(h.posted.borrow().is_empty() && h.acted.borrow().is_empty());
    assert_eq!(c.ink.len(), 5);
    command(&mut brain, &mut c, json!([{"cmd_id":"clear", "line":"clear", "mode":"guide"}]));
    assert!(c.ink.is_empty());
}

#[test]
fn wire_ink_expires_and_escape_clears_without_stopping_guide_on_user_clicks() {
    let (mut c, mut brain, h) = session(Mode::Guide, false);
    c.capture_once().unwrap();
    while !brain.idle() {}
    brain.say("ink.draw", json!({"shape":"rect", "params":{"x":10,"y":20,"w":40,"h":30}, "ttl_ms":1000, "color":"#4285ff"}));
    assert!(matches!(c.pump(T).unwrap(), Some(BrainEvent::Ink(_))));
    assert_eq!(c.ink[0].rect, Some([10.5,20.5,40.0,30.0]));
    assert_eq!(c.ink[0].color.as_deref(), Some("#4285ff"));
    h.user_events.borrow_mut().push_back(UserEvent { kind: UserEventKind::MouseDown, tag: 0, t: 0.1 });
    c.poll_user_input().unwrap();
    assert!(!c.stopped() && c.ink.len() == 1);
    h.user_events.borrow_mut().push_back(UserEvent { kind: UserEventKind::KeyDown { escape: true }, tag: 0, t: 1.0 });
    c.poll_user_input().unwrap();
    assert!(c.ink.is_empty() && !c.stopped());
    brain.say("ink.draw", json!({"shape":"text", "params":{"x":1,"y":1,"text":"gone"}, "ttl_ms":0}));
    c.pump(T).unwrap();
    assert!(c.ink.is_empty());
    brain.say("ink.draw", json!({"shape":"clear", "params":{}}));
    c.pump(T).unwrap();
    assert_eq!(c.guide.last().unwrap().kind, "clear");
}

#[test]
fn takeover_during_delivery_nacks_pending_commands_and_releases_agent_holds() {
    let (mut c, mut brain, h) = session(Mode::Drive, false);
    c.cfg.drive_consent = true;
    c.capture_once().unwrap();
    while !brain.idle() {}
    h.during_post.borrow_mut().push(UserEvent { kind: UserEventKind::MouseDown, tag: 0, t: 1.0 });
    brain.say("computer.commands", json!({"cmds":[
        {"cmd_id":"hold", "line":"hold ctrl", "mode":"drive", "frame_seq":1},
        {"cmd_id":"later", "line":"click 1 2", "mode":"drive", "frame_seq":1}
    ]}));
    c.pump(T).unwrap();
    assert_eq!(brain.expect("computer.input.nack"), json!({"scope":"user-input", "cmd_ids":["hold","later"], "released":["ctrl"]}));
    let results = brain.expect("computer.command.results");
    assert!(results["results"].as_array().unwrap().iter().all(|r| r["ok"] == false));
    assert_eq!(h.posted.borrow().len(), 1);
    assert_eq!(*h.released.borrow(), vec!["ctrl"]);
    assert!(h.held.borrow().is_empty());
    let next = command(&mut brain, &mut c, json!([{"cmd_id":"next", "line":"hold shift", "mode":"drive", "frame_seq":1}]));
    assert_eq!(next[0]["ok"], true);
    h.user_events.borrow_mut().extend([
        UserEvent { kind: UserEventKind::KeyDown { escape: true }, tag: 0, t: 2.0 },
        UserEvent { kind: UserEventKind::KeyDown { escape: true }, tag: 0, t: 2.2 }
    ]);
    c.poll_user_input().unwrap();
    brain.expect("computer.input.nack");
    brain.expect("computer.input.nack");
    assert!(c.stopped() && !c.cfg.drive_consent && h.held.borrow().is_empty());
    assert!(!c.capture_once().unwrap());
}
