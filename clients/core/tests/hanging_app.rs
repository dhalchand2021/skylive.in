//! A program that hangs while the agent reads or presses its controls: the
//! user must still be able to stop at once. The "program" is a thread that
//! waits; nothing on this machine is touched.

use std::sync::atomic::{AtomicBool, AtomicU64, Ordering::SeqCst};
use std::sync::{Arc, Mutex};
use std::thread::{JoinHandle, sleep, spawn};
use std::time::{Duration, Instant};

use freefall_client_core::backend::{Accessibility, AxAction};
use freefall_client_core::fakes::{self, FakeHandles};
use freefall_client_core::offthread::{INTERRUPTED, NOT_ANSWERING, OffThread, Permit};
use freefall_client_core::privacy::{AxNode, CaptureScope, TargetBinding};
use freefall_client_core::protocol::{AxElement, Mode};
use freefall_client_core::safety::{UserEvent, UserEventKind};
use freefall_client_core::transport::{MemTransport, Transport, mem_pair};
use freefall_client_core::{Client, ClientConfig};
use serde_json::{Value, json};

const APP: TargetBinding = TargetBinding {
    pid: 4242,
    start_time: 1,
};
const AT_ONCE: Duration = Duration::from_millis(500);
const LONG: Duration = Duration::from_secs(60);
const SHORT: Duration = Duration::from_millis(200);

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
            sleep(Duration::from_millis(2));
        }
        self.waiting.store(false, SeqCst);
    }
    fn ax(&self, limit: Duration) -> OffThread {
        let (stops, takeovers, app) = (self.stops.clone(), self.takeovers.clone(), self.clone());
        let signals = move || (stops.load(SeqCst), takeovers.load(SeqCst));
        OffThread::start(limit, Box::new(signals), move |permit| Ok(Slow { app, permit })).unwrap()
    }
    /// Once the app is being waited for, do `then` on another thread.
    fn when_waiting(&self, then: impl FnOnce(&App) + Send + 'static) -> JoinHandle<Instant> {
        let app = self.clone();
        spawn(move || {
            while !app.waiting.load(SeqCst) {
                sleep(Duration::from_millis(1));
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
        self.takeovers.fetch_add(1, SeqCst);
    }
    fn escape_twice(&self) {
        self.user(UserEventKind::KeyDown { escape: true }, 2);
        self.stops.fetch_add(1, SeqCst);
    }
}

struct Slow {
    app: App,
    permit: Permit,
}

impl Accessibility for Slow {
    fn tree(&mut self, _: TargetBinding, _: [f64; 4], _: [u32; 2]) -> Result<Vec<AxNode>, String> {
        self.app.answer();
        Ok(vec![AxNode {
            role: "button".into(),
            title: Some("Next".into()),
            enabled: true,
            owner: Some(APP),
            rect: [600, 300, 80, 30],
            ..Default::default()
        }])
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

/// A Drive session on the app that already holds shift down. Then it hangs.
fn holding(limit: Duration) -> (Client<MemTransport>, MemTransport, FakeHandles, App) {
    let (end, mut brain) = mem_pair();
    let (mut backends, h) = fakes::backends(Some(APP));
    let app = App::default();
    backends.ax = Box::new(app.ax(limit));
    let mut cfg = ClientConfig::new("freefall-test/0.1");
    cfg.mode = Mode::Drive;
    cfg.drive_consent = true;
    cfg.scope = CaptureScope::Private {
        display: 1,
        binding: APP,
        name: "FixtureApp".into(),
    };
    say(&mut brain, "session.created", json!({"session": "s_1", "brain": "b"}));
    let mut c = Client::new(cfg, end, backends);
    let events = app.events.clone();
    c.set_user_monitor(Box::new(move || std::mem::take(&mut *events.lock().unwrap())));
    c.start(Duration::from_secs(1)).unwrap();
    assert!(c.capture_once().unwrap());
    commands(&mut brain, &["hold shift"]);
    c.pump(Duration::from_secs(1)).unwrap();
    assert_eq!(h.held.borrow().names(), ["shift"]);
    c.results.clear();
    app.hangs.store(true, SeqCst);
    (c, brain, h, app)
}

fn commands(brain: &mut MemTransport, lines: &[&str]) {
    let element = json!({"table": "t1", "n": 1});
    let cmds: Vec<Value> = (lines.iter().enumerate())
        .map(|(i, l)| {
            let cmd_id = format!("c{i}");
            json!({"cmd_id": cmd_id, "line": l, "frame_seq": 1, "mode": "drive", "element": element})
        })
        .collect();
    say(brain, "computer.commands", json!({ "cmds": cmds }));
}

/// Both presses are refused, each once, as the user's interruption.
fn both_interrupted(c: &Client<MemTransport>) {
    let ids: Vec<&str> = c.results.iter().map(|r| r.cmd_id.as_str()).collect();
    assert_eq!(ids, ["c0", "c1"]);
    for r in &c.results {
        assert_eq!(r.error.as_deref(), Some("bad_command: interrupted by the user"));
    }
}

#[test]
fn escape_twice_works_at_once_while_the_app_hangs() {
    let (mut c, mut brain, h, app) = holding(LONG);
    let user = app.when_waiting(App::escape_twice);
    commands(&mut brain, &["press #1", "press #1"]);
    c.pump(Duration::from_secs(1)).unwrap();
    assert!(user.join().unwrap().elapsed() < AT_ONCE);
    assert!(c.stopped() && h.held.borrow().is_empty(), "stopped, and shift is up");
    both_interrupted(&c);
    app.hangs.store(false, SeqCst);
    c.pump(AT_ONCE).unwrap();
    assert_eq!(app.pressed.load(SeqCst), 0, "nothing runs when the app wakes up");
}

#[test]
fn a_takeover_works_at_once_while_the_app_hangs() {
    let (mut c, mut brain, h, app) = holding(LONG);
    let user = app.when_waiting(|a| a.user(UserEventKind::MouseDown, 1));
    commands(&mut brain, &["press #1", "press #1"]);
    c.pump(Duration::from_secs(1)).unwrap();
    assert!(user.join().unwrap().elapsed() < AT_ONCE);
    assert!(!c.stopped() && h.held.borrow().is_empty());
    both_interrupted(&c);
    assert_eq!(app.pressed.load(SeqCst), 0);
}

#[test]
fn escape_twice_works_at_once_while_a_frame_waits_for_the_controls() {
    let (mut c, _brain, h, app) = holding(LONG);
    let user = app.when_waiting(App::escape_twice);
    assert!(c.capture_once().unwrap());
    c.poll_user().unwrap(); // the run loop's next step
    assert!(user.join().unwrap().elapsed() < AT_ONCE);
    assert!(c.stopped() && h.held.borrow().is_empty());
}

#[test]
fn an_app_that_hangs_does_not_end_the_run_and_is_read_again_when_it_answers() {
    let (mut c, mut brain, _h, app) = holding(SHORT);
    assert!(c.capture_once().unwrap(), "the frame still goes out");
    assert_eq!(c.log.last().unwrap(), NOT_ANSWERING);
    let again = Instant::now();
    commands(&mut brain, &["press #1"]);
    c.pump(Duration::from_secs(1)).unwrap();
    assert!(again.elapsed() < SHORT, "the limit is paid once");
    assert_eq!(c.results[0].error.as_deref(), Some(NOT_ANSWERING));

    app.hangs.store(false, SeqCst);
    sleep(SHORT); // the read that was given up ends
    c.results.clear();
    commands(&mut brain, &["press #1"]);
    c.pump(Duration::from_secs(1)).unwrap();
    assert!(c.results[0].ok, "{:?}", c.results);
    assert_eq!(app.pressed.load(SeqCst), 1);
}

#[test]
fn a_press_that_was_given_up_never_happens_later() {
    let app = App::default();
    let mut ax = app.ax(LONG);
    app.hangs.store(true, SeqCst);
    let user = app.when_waiting(App::escape_twice);
    let r = ax.act(APP, &AxElement::default(), &AxAction::Press);
    assert_eq!(r.unwrap_err(), INTERRUPTED);
    user.join().unwrap();
    // Until the session watches again, nothing else of that round goes out.
    app.hangs.store(false, SeqCst);
    let r = ax.act(APP, &AxElement::default(), &AxAction::Press);
    assert_eq!(r.unwrap_err(), INTERRUPTED);
    ax.watch(false);
    ax.tree(APP, [0.0; 4], [1, 1]).unwrap(); // behind the press: it is over
    assert_eq!(app.pressed.load(SeqCst), 0);

    // Already sent: say so, and do not call it "not done".
    app.hangs_late.store(true, SeqCst);
    let user = app.when_waiting(App::escape_twice);
    let e = ax.act(APP, &AxElement::default(), &AxAction::Press).unwrap_err();
    assert!(e.contains("may still"), "{e}");
    user.join().unwrap();
    assert_eq!(app.pressed.load(SeqCst), 1);
    app.hangs.store(false, SeqCst);
}

#[test]
fn dropping_offthread_withdraws_an_inflight_permit() {
    let app = App::default();
    let app_for_worker = app.clone();
    let trips = Arc::new(AtomicU64::new(0));
    let trips_sig = trips.clone();
    // Panic inside signals() on the first poll after the worker starts hanging,
    // unwinding OffThread::call before give_up() withdraws the permit so Drop must.
    let mut ax = OffThread::start(
        LONG,
        Box::new(move || {
            if trips_sig.fetch_add(1, SeqCst) >= 3 {
                panic!("simulated caller unwind");
            }
            (0, 0)
        }),
        move |permit| {
            Ok(Slow {
                app: app_for_worker,
                permit,
            })
        },
    )
    .unwrap();
    app.hangs.store(true, SeqCst);
    let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(move || {
        let _ = ax.act(APP, &AxElement::default(), &AxAction::Press);
    }));
    app.hangs.store(false, SeqCst);
    sleep(Duration::from_millis(40));
    assert_eq!(app.pressed.load(SeqCst), 0, "Drop must withdraw the in-flight permit");
}

#[test]
fn a_panicking_worker_does_not_leave_running_stuck() {
    struct Panics;
    impl Accessibility for Panics {
        fn tree(&mut self, _: TargetBinding, _: [f64; 4], _: [u32; 2]) -> Result<Vec<AxNode>, String> {
            panic!("simulated worker panic");
        }
        fn act(&mut self, _: TargetBinding, _: &AxElement, _: &AxAction) -> Result<&'static str, String> {
            Ok("ok")
        }
    }
    let mut ax = OffThread::start(LONG, Box::new(|| (0, 0)), |_| Ok(Panics)).unwrap();
    let first = ax.tree(APP, [0.0; 4], [1, 1]).unwrap_err();
    assert!(first.contains("ended"), "{first}");
    // Subsequent calls must return immediately rather than waiting `LONG` for `running`.
    let start = Instant::now();
    let second = ax.tree(APP, [0.0; 4], [1, 1]).unwrap_err();
    assert!(second.contains("ended"), "{second}");
    assert!(start.elapsed() < AT_ONCE, "stuck waiting on panicked job");
}

#[test]
fn rapid_back_to_back_calls_do_not_stall_on_running_flag() {
    let app = App::default();
    let mut ax = app.ax(LONG);
    let start = Instant::now();
    for _ in 0..40 {
        ax.tree(APP, [0.0; 4], [1, 1]).unwrap();
    }
    // Without dropping RunningGuard before tx.send, 40 sequential calls would
    // frequently sleep 10 ms (LOOK_EVERY) each -> ~400 ms; with early drop, ~1 ms.
    assert!(
        start.elapsed() < Duration::from_millis(200),
        "elapsed {:?}",
        start.elapsed()
    );
}
