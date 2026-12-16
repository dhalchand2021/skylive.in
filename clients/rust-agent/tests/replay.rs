//! F02 standalone regression harness.
//! Virtual timestamps, fake sink, no OS, no threads, no wall clock.

use freefall_rust_agent::session::{Error, Event, Id, Input, Session};

fn outcome<T>(r: &Result<T, Error>) -> &'static str {
    match r {
        Ok(_) => "ok",
        Err(Error::Busy) => "busy",
        Err(Error::Stale) => "stale",
        Err(Error::InvalidTransition) => "invalid-transition",
        Err(_) => "other",
    }
}

/// Deterministic virtual clock; monotonic ticks, no OS time.
#[derive(Default)]
struct Clock(u64);

impl Clock {
    fn tick(&mut self) -> u64 {
        let t = self.0;
        self.0 += 1;
        t
    }
}

/// Fake sink; records only harness-issued lines.
#[derive(Default)]
struct Sink(Vec<String>);

impl Sink {
    fn log(&mut self, at: u64, msg: String) {
        self.0.push(format!("t{at} {msg}"));
    }
    fn trace(&self) -> String {
        self.0.join("|")
    }
}

fn start(sess: &mut Session, sink: &mut Sink, t: u64, input: Input) -> Option<Id> {
    let r = sess.start(input);
    sink.log(t, format!("start {:?}={}", input, outcome(&r)));
    r.ok()
}

fn apply(sess: &mut Session, sink: &mut Sink, t: u64, id: Id, ev: Event) {
    sink.log(t, format!("{}={}", event_tag(ev), outcome(&sess.apply(id, ev))));
}

fn deliver(sess: &Session, sink: &mut Sink, t: u64, id: Id, kind: &str) {
    let result = if sess
        .active()
        .is_some_and(|a| a.id == id && a.phase == freefall_rust_agent::session::Phase::Running)
    {
        "accepted"
    } else {
        "discarded"
    };
    sink.log(t, format!("{kind}={result}"));
}

fn event_tag(ev: Event) -> &'static str {
    match ev {
        Event::RequestApproval => "request-approval",
        Event::Approve => "approve",
        Event::Pause => "pause",
        Event::Resume => "resume",
        Event::Finish => "finish",
        Event::Abort => "abort",
    }
}

#[test]
fn f02_simultaneous_input_exact_trace_x10() {
    const FIXTURE: &[&str] = &["t0 start Speech=ok", "t0 start Text=busy"];
    for _ in 0..10 {
        let mut clock = Clock::default();
        let mut sink = Sink::default();
        let mut sess = Session::default();
        let kept = start(&mut sess, &mut sink, clock.tick(), Input::Speech).unwrap();
        start(&mut sess, &mut sink, 0, Input::Text);
        assert_eq!(sink.trace(), FIXTURE.join("|"));
        let a = sess.active().unwrap();
        assert_eq!(a.input, Input::Speech);
        assert_eq!(a.id, kept);
    }
}

#[test]
fn f02_abort_before_next_step_exact_trace_x10() {
    const FIXTURE: &[&str] = &[
        "t0 start Speech=ok",
        "t1 abort=ok",
        "t2 resume=stale",
        "t3 step=discarded",
        "t4 start Text=ok",
    ];
    for _ in 0..10 {
        let mut clock = Clock::default();
        let mut sink = Sink::default();
        let mut sess = Session::default();
        let id = start(&mut sess, &mut sink, clock.tick(), Input::Speech).unwrap();
        apply(&mut sess, &mut sink, clock.tick(), id, Event::Abort);
        apply(&mut sess, &mut sink, clock.tick(), id, Event::Resume);
        deliver(&sess, &mut sink, clock.tick(), id, "step");
        start(&mut sess, &mut sink, clock.tick(), Input::Text);
        assert_eq!(sink.trace(), FIXTURE.join("|"));
    }
}

#[test]
fn f02_stale_prewarm_after_restart_exact_trace_x10() {
    const FIXTURE: &[&str] = &[
        "t0 start Speech=ok",
        "t1 abort=ok",
        "t2 start Text=ok",
        "t3 frame=discarded",
        "t4 frame=accepted",
    ];
    for _ in 0..10 {
        let mut clock = Clock::default();
        let mut sink = Sink::default();
        let mut sess = Session::default();
        let old = start(&mut sess, &mut sink, clock.tick(), Input::Speech).unwrap();
        apply(&mut sess, &mut sink, clock.tick(), old, Event::Abort);
        let cur = start(&mut sess, &mut sink, clock.tick(), Input::Text).unwrap();
        let before = sess.active();
        deliver(&sess, &mut sink, clock.tick(), old, "frame");
        deliver(&sess, &mut sink, clock.tick(), cur, "frame");
        assert_eq!(sink.trace(), FIXTURE.join("|"));
        assert_eq!(sess.active(), before);
        assert_ne!(old, cur);
    }
}

#[test]
fn f02_stale_approval_after_restart_exact_trace_x10() {
    const FIXTURE: &[&str] = &[
        "t0 start Speech=ok",
        "t1 abort=ok",
        "t2 start Text=ok",
        "t3 request-approval=ok",
        "t4 approve=stale",
    ];
    for _ in 0..10 {
        let mut clock = Clock::default();
        let mut sink = Sink::default();
        let mut sess = Session::default();
        let old = start(&mut sess, &mut sink, clock.tick(), Input::Speech).unwrap();
        apply(&mut sess, &mut sink, clock.tick(), old, Event::Abort);
        let cur = start(&mut sess, &mut sink, clock.tick(), Input::Text).unwrap();
        apply(&mut sess, &mut sink, clock.tick(), cur, Event::RequestApproval);
        let before = sess.active();
        apply(&mut sess, &mut sink, clock.tick(), old, Event::Approve);
        assert_eq!(sink.trace(), FIXTURE.join("|"));
        assert_eq!(sess.active(), before);
        assert_ne!(old, cur);
    }
}

#[test]
fn f02_triple_abort_exact_trace_x10() {
    const FIXTURE: &[&str] = &["t0 start Speech=ok", "t1 abort=ok", "t2 abort=stale", "t3 abort=stale"];
    for _ in 0..10 {
        let mut clock = Clock::default();
        let mut sink = Sink::default();
        let mut sess = Session::default();
        let id = start(&mut sess, &mut sink, clock.tick(), Input::Speech).unwrap();
        for _ in 0..3 {
            apply(&mut sess, &mut sink, clock.tick(), id, Event::Abort);
        }
        assert_eq!(sink.trace(), FIXTURE.join("|"));
        assert!(sess.active().is_none());
    }
}
