//! A program that hangs while the agent reads or presses its controls: the
//! user must still be able to stop at once. The "program" is a thread that
//! waits; nothing on this machine is touched.

use std::sync::atomic::{AtomicBool, AtomicU64, Ordering::SeqCst};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant};

use freefall_client_core::backend::{Accessibility, AxAction, Seen, Spot};
use freefall_client_core::fakes::{self, FakeHandles};
use freefall_client_core::offthread::{INTERRUPTED, NOT_ANSWERING, OffThread, Permit};
use freefall_client_core::privacy::{AxNode, TargetBinding};
use freefall_client_core::protocol::{AxElement, Mode};
use freefall_client_core::safety::{self, ConfirmPolicy, UserEvent, UserEventKind};
use freefall_client_core::session::Event;
use freefall_client_core::transport::{MemTransport, Transport, mem_pair};
use freefall_client_core::{Client, ClientConfig};
use serde_json::{Value, json};

const APP: TargetBinding = TargetBinding {
    pid: 4242,
    start_time: 1,
};
const AT_ONCE: Duration = Duration::from_millis(500);
const LONG: Duration = Duration::from_secs(60);

/// `safety::leave` counts for the whole process, so one test at a time.
static ALONE: Mutex<()> = Mutex::new(());

#[derive(Clone, Default)]
struct App {
    hangs: Arc<AtomicBool>,
    /// Hang only after the press went out.
    hangs_late: Arc<AtomicBool>,
    waiting: Arc<AtomicBool>,
    pressed: Arc<AtomicU64>,
    stops: Arc<AtomicU64>,
    takeovers: Arc<AtomicU64>,
    events: Arc<Mutex<Vec<UserEvent>>>,
}

impl App {
    fn answer(&self) {
        let until = Instant::now() + Duration::from_secs(20); // never forever
        while self.hangs.load(SeqCst) && Instant::now() < until {
            self.waiting.store(true, SeqCst);
            std::thread::sleep(Duration::from_millis(2));
        }
        self.waiting.store(false, SeqCst);
    }
    fn ax(&self, limit: Duration) -> OffThread {
        let (stops, takeovers, app) = (self.stops.clone(), self.takeovers.clone(), self.clone());
        let signals = move || (stops.load(SeqCst) + safety::leaving(), takeovers.load(SeqCst));
        OffThread::start(limit, Box::new(signals), move |permit| Ok(Slow { app, permit })).unwrap()
    }
    /// Once the app is being waited for, do `then` on another thread.
    fn when_waiting(&self, then: impl FnOnce(&App) + Send + 'static) -> std::thread::JoinHandle<Instant> {
        let app = self.clone();
        std::thread::spawn(move || {
            while !app.waiting.load(SeqCst) {
                std::thread::sleep(Duration::from_millis(1));
            }
            then(&app);
            Instant::now()
        })
    }
    fn user(&self, kind: UserEventKind, times: usize) {
        for i in 0..times {
            let t = 1.0 + i as f64 * 0.1;
            self.events.lock().unwrap().push(UserEvent { kind, tag: 0, t });
        }
    }
    fn escape_twice(&self) {
        self.user(UserEventKind::KeyDown { escape: true }, 2);
        self.takeovers.fetch_add(1, SeqCst);
        self.stops.fetch_add(1, SeqCst);
    }
}

struct Slow {
    app: App,
    permit: Permit,
}

impl Accessibility for Slow {
    fn seen(&mut self, _: Spot, _: Option<TargetBinding>) -> Result<Seen, String> {
        self.app.answer();
        Ok(Seen {
            names: vec!["Next".into()],
            ..Default::default()
        })
    }
    fn tree(&mut self, _: TargetBinding, _: [f64; 4], _: [u32; 2]) -> Result<Vec<AxNode>, String> {
        self.app.answer();
        Ok(Vec::new())
    }
    fn act(&mut self, _: TargetBinding, _: &AxElement, _: &AxAction) -> Result<&'static str, String> {
        self.app.answer();
        self.permit.take()?;
        self.app.pressed.fetch_add(1, SeqCst);
        if self.app.hangs_late.load(SeqCst) {
            self.app.hangs.store(true, SeqCst);
            self.app.answer();
        }
        Ok("ax-press")
    }
}

fn say(brain: &mut MemTransport, kind: &str, data: Value) {
    let t = json!({"type": kind, "id": "e", "session": "s_1", "ts": 1.0, "data": data});
    brain.send_text(t.to_string()).unwrap();
}

/// A Drive session on the whole screen that already holds shift down.
fn holding(
    limit: Duration,
) -> (
    Client<MemTransport>,
    MemTransport,
    FakeHandles,
    App,
    MutexGuard<'static, ()>,
) {
    let alone = ALONE.lock().unwrap_or_else(|e| e.into_inner());
    let (end, mut brain) = mem_pair();
    let (mut backends, h) = fakes::backends(None);
    let app = App::default();
    backends.ax = Box::new(app.ax(limit));
    let mut cfg = ClientConfig::new("freefall-test/0.1");
    cfg.mode = Mode::Drive;
    cfg.drive_consent = true;
    cfg.confirm = ConfirmPolicy::Ask;
    cfg.events = true;
    say(&mut brain, "session.created", json!({"session": "s_1", "brain": "b"}));
    let mut c = Client::new(cfg, end, backends);
    let events = app.events.clone();
    c.set_user_monitor(Box::new(move || std::mem::take(&mut *events.lock().unwrap())));
    c.start(Duration::from_secs(1)).unwrap();
    assert!(c.capture_once().unwrap());
    commands(&mut brain, &["hold shift"]);
    c.pump(Duration::from_secs(1)).unwrap();
    assert_eq!(h.held.borrow().names(), ["shift"]);
    h.posted.borrow_mut().clear();
    app.hangs.store(true, SeqCst);
    (c, brain, h, app, alone)
}

fn commands(brain: &mut MemTransport, lines: &[&str]) {
    let cmds: Vec<Value> = (lines.iter().enumerate())
        .map(|(i, l)| json!({"cmd_id": format!("c{i}"), "line": l, "frame_seq": 1, "mode": "drive"}))
        .collect();
    say(brain, "computer.commands", json!({ "cmds": cmds }));
}

fn asked(c: &mut Client<MemTransport>) -> Option<String> {
    c.take_events().into_iter().find_map(|e| match e {
        Event::Json(v) if v["ev"] == "confirm" => Some(v["summary"].as_str().unwrap().to_string()),
        _ => None,
    })
}

fn clicks(h: &FakeHandles) -> usize {
    let posted = h.posted.borrow();
    posted
        .iter()
        .filter(|(_, e)| e.to_string().contains("mouse_down"))
        .count()
}

#[test]
fn escape_twice_works_at_once_while_the_app_hangs() {
    let (mut c, mut brain, h, app, _alone) = holding(LONG);
    let user = app.when_waiting(App::escape_twice);
    commands(&mut brain, &["click 10 10", "click 20 20"]);
    c.pump(Duration::from_secs(1)).unwrap();
    assert!(user.join().unwrap().elapsed() < AT_ONCE);
    assert!(c.stopped() && h.held.borrow().is_empty(), "stopped, and shift is up");
    assert!(asked(&mut c).is_none(), "no question after a stop");
    app.hangs.store(false, SeqCst);
    c.pump(AT_ONCE).unwrap();
    assert_eq!(clicks(&h), 0, "nothing runs when the app wakes up");
}

#[test]
fn a_takeover_works_at_once_while_the_app_hangs() {
    let (mut c, mut brain, h, app, _alone) = holding(LONG);
    let user = app.when_waiting(|a| {
        a.user(UserEventKind::MouseDown, 1);
        a.takeovers.fetch_add(1, SeqCst);
    });
    commands(&mut brain, &["click 10 10", "click 20 20"]);
    c.pump(Duration::from_secs(1)).unwrap();
    assert!(user.join().unwrap().elapsed() < AT_ONCE);
    assert!(!c.stopped() && !c.busy() && h.held.borrow().is_empty());
    assert!(asked(&mut c).is_none());
    assert_eq!(clicks(&h), 0);
}

#[test]
fn the_stop_button_works_at_once_while_the_app_hangs() {
    let (mut c, mut brain, h, app, _alone) = holding(LONG);
    let user = app.when_waiting(|_| safety::leave());
    commands(&mut brain, &["click 10 10", "click 20 20"]);
    c.pump(Duration::from_secs(1)).unwrap();
    assert!(user.join().unwrap().elapsed() < AT_ONCE);
    app.hangs.store(false, SeqCst);
    // Even before the host gets to the operation, nothing more runs.
    c.pump(AT_ONCE).unwrap();
    assert_eq!(clicks(&h), 0);
    assert!(asked(&mut c).is_none());
    c.stop_all().unwrap(); // what the host does with it
    assert!(h.held.borrow().is_empty());
}

#[test]
fn a_stop_during_a_read_that_succeeds_still_comes_first() {
    let (mut c, mut brain, h, app, _alone) = holding(LONG);
    // Only the events, as if the answer came in the same instant.
    let user = app.when_waiting(|a| {
        a.user(UserEventKind::KeyDown { escape: true }, 2);
        a.hangs.store(false, SeqCst);
    });
    commands(&mut brain, &["click 10 10"]);
    c.pump(Duration::from_secs(1)).unwrap();
    user.join().unwrap();
    assert!(c.stopped());
    assert_eq!(clicks(&h), 0);
}

#[test]
fn without_a_stop_the_user_is_asked_after_the_limit_and_an_awake_app_is_read_again() {
    let (mut c, mut brain, h, app, _alone) = holding(Duration::from_millis(200));
    commands(&mut brain, &["click 10 10"]);
    c.pump(Duration::from_secs(1)).unwrap();
    assert!(asked(&mut c).unwrap().contains("not responding"));
    assert_eq!(clicks(&h), 0);

    let mut ax = app.ax(Duration::from_millis(200));
    assert_eq!(ax.seen(Spot::Focus, None).unwrap_err(), NOT_ANSWERING);
    let again = Instant::now();
    assert_eq!(ax.seen(Spot::Focus, None).unwrap_err(), NOT_ANSWERING);
    assert!(again.elapsed() < Duration::from_millis(100), "the limit is paid once");
    app.hangs.store(false, SeqCst);
    let until = Instant::now() + Duration::from_secs(2);
    while ax.seen(Spot::Focus, None).is_err() {
        assert!(Instant::now() < until);
        std::thread::sleep(Duration::from_millis(5));
    }
}

#[test]
fn a_press_that_was_given_up_never_happens_later() {
    let _alone = ALONE.lock().unwrap_or_else(|e| e.into_inner());
    let app = App::default();
    let mut ax = app.ax(LONG);
    app.hangs.store(true, SeqCst);
    ax.watch(false);
    let user = app.when_waiting(|a| _ = a.stops.fetch_add(1, SeqCst));
    let r = ax.act(APP, &AxElement::default(), &AxAction::Press);
    assert_eq!(r.unwrap_err(), INTERRUPTED);
    user.join().unwrap();
    app.hangs.store(false, SeqCst);
    ax.watch(false);
    ax.seen(Spot::Focus, None).unwrap(); // behind the press: it is over
    assert_eq!(app.pressed.load(SeqCst), 0);

    // Already sent: say so, and do not call it "not done".
    app.hangs_late.store(true, SeqCst);
    let user = app.when_waiting(|a| _ = a.stops.fetch_add(1, SeqCst));
    let e = ax.act(APP, &AxElement::default(), &AxAction::Press).unwrap_err();
    assert!(e.contains("may still"), "{e}");
    user.join().unwrap();
    assert_eq!(app.pressed.load(SeqCst), 1);
    app.hangs.store(false, SeqCst);
}
