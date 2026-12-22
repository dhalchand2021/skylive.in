//! The bridge between a desktop app and one client session: the app writes
//! one JSON request per line on stdin, the client one JSON event per line on
//! stdout. The app draws; capture, safety and acting stay in this process.
//!
//! Order, the same as the terminal client's:
//! 1. `ready`: a connection check that names who the brain sends data to. It
//!    builds no screen backend, so no Wayland screen-share dialog opens.
//! 2. `consent` from the app, unless an earlier yes covers those names.
//! 3. The first `ask` or `audio` opens the real backends and the session. It
//!    then stays open, and frames go out only while a request is running.

use std::collections::BTreeSet;
use std::io::BufRead;
use std::rc::Rc;
use std::sync::mpsc::{Receiver, RecvTimeoutError, channel};
use std::time::{Duration, Instant};

use serde::Deserialize;
use serde_json::{Value, json};

use crate::backend::Backends;
use crate::consent::Gate;
use crate::disclosure;
use crate::fakes;
use crate::owner;
use crate::privacy::{CaptureScope, TargetBinding};
use crate::protocol::{BrainEvent, Mode, SessionCreated};
use crate::safety::ConfirmPolicy;
use crate::session::{Client, ClientConfig, UserMonitor};
use crate::transport::{Transport, WsTransport};

const CONNECT: Duration = Duration::from_secs(5);
const POLL: Duration = Duration::from_millis(50);
const FRAME_EVERY: Duration = Duration::from_secs(1);
/// How long frames go out for a request the brain has not made a task of yet
/// (speech is transcribed first).
const REQUEST_GRACE: Duration = Duration::from_secs(30);

/// One line from the app.
#[derive(Deserialize, Debug, Clone, PartialEq)]
#[serde(tag = "cmd", rename_all = "snake_case")]
pub enum Request {
    Consent {
        accepted: bool,
    },
    Ask {
        text: String,
    },
    /// Push to talk: PCM16, 24 kHz, mono, as hex.
    Audio {
        pcm: String,
    },
    AudioEnd,
    Confirm {
        id: String,
        approved: bool,
    },
    Stop,
    Quit,
    /// A line this version does not understand.
    #[serde(skip)]
    Invalid(String),
}

/// Writes one event to the app.
pub type Emit = Rc<dyn Fn(Value)>;

pub struct Config {
    pub client_name: String,
    pub brain: String,
    pub mode: Mode,
    /// The app's name for the brain (Private mode), never a pid.
    pub app_name: Option<String>,
}

/// The real backends of a session, opened on the first request.
pub struct Opened {
    pub backends: Backends,
    /// The bound app instance; None shares the full screen.
    pub target: Option<TargetBinding>,
    pub user_events: UserMonitor,
    /// The frames say where they are on the desktop. False for one window
    /// shared through the Wayland portal, which does not.
    pub on_desktop: bool,
}

pub fn parse(line: &str) -> Request {
    serde_json::from_str(line).unwrap_or_else(|e| Request::Invalid(e.to_string()))
}

/// Reads requests on a thread. The end of input is a quit: a client never
/// outlives its app.
pub fn read_requests(input: impl BufRead + Send + 'static) -> Receiver<Request> {
    let (tx, rx) = channel();
    std::thread::spawn(move || {
        for line in input.lines().map_while(Result::ok) {
            if !line.trim().is_empty() && tx.send(parse(&line)).is_err() {
                return;
            }
        }
        let _ = tx.send(Request::Quit);
    });
    rx
}

fn from_hex(s: &str) -> Option<Vec<u8>> {
    let nibble = |b: u8| (b as char).to_digit(16).map(|d| d as u8);
    s.as_bytes()
        .chunks(2)
        .map(|pair| match pair {
            [a, b] => Some(nibble(*a)? << 4 | nibble(*b)?),
            _ => None,
        })
        .collect()
}

fn error(emit: &Emit, code: &str, message: impl Into<String>) {
    emit(json!({"event": "error", "code": code, "message": message.into()}));
}

fn connect(cfg: &Config, opened: Opened) -> Result<(Client<WsTransport>, SessionCreated), String> {
    let mut c = ClientConfig::new(&cfg.client_name);
    c.mode = cfg.mode;
    c.confirm = ConfirmPolicy::Ask;
    c.owner_token = owner::from_env(&cfg.brain);
    if let Some(binding) = opened.target {
        c.scope = CaptureScope::Private {
            display: 1,
            binding,
            name: cfg.app_name.clone().unwrap_or_else(|| "the app".into()),
        };
    }
    let mut client = Client::new(c, WsTransport::connect(&cfg.brain, CONNECT)?, opened.backends);
    client.set_user_monitor(opened.user_events);
    let created = client.start(CONNECT)?;
    Ok((client, created))
}

fn recipients(cfg: &Config, created: &SessionCreated) -> Vec<String> {
    let mut to = disclosure::recipients(created, &disclosure::env_base_url);
    to.extend(disclosure::brain_recipient(&cfg.brain));
    to
}

/// Serve one app until it quits. `gate` is None only for fake backends, which
/// never see this computer's screen. An error means the session is over.
pub fn run(
    cfg: &Config,
    gate: Option<Gate>,
    open: &mut dyn FnMut() -> Result<Opened, String>,
    requests: &Receiver<Request>,
    emit: Emit,
) -> Result<(), String> {
    let check = Opened {
        backends: fakes::backends(None).0,
        target: None,
        user_events: Box::new(Vec::new),
        on_desktop: false,
    };
    let to = {
        let (_client, created) = connect(
            &Config {
                client_name: cfg.client_name.clone(),
                brain: cfg.brain.clone(),
                mode: Mode::DryRun,
                app_name: None,
            },
            check,
        )?;
        let to = recipients(cfg, &created);
        emit(json!({
            "event": "ready",
            "brain": created.brain,
            "provider": created.provider,
            "verified": owner::from_env(&cfg.brain).is_some(),
            "recipients": to,
            "consent_needed": gate.as_ref().is_some_and(|g| !g.covers(&to)),
        }));
        to
    };
    let covered = |to: &[String]| gate.as_ref().is_none_or(|g| g.covers(to));
    // The rest of a recording whose start was refused: told once, then dropped,
    // so speech never asks for the screen again by itself.
    let mut refused = false;
    loop {
        let request = match requests.recv() {
            Ok(r) => r,
            Err(_) => return Ok(()),
        };
        match request {
            Request::Quit => return Ok(()),
            Request::Audio { .. } if refused => {}
            Request::Consent { accepted } => {
                if let Some(g) = gate.as_ref().filter(|_| accepted) {
                    g.accept(&to)?;
                }
                emit(json!({"event": "consent", "accepted": covered(&to)}));
            }
            Request::Ask { .. } | Request::Audio { .. } if !covered(&to) => {
                refused = matches!(request, Request::Audio { .. });
                error(
                    &emit,
                    "consent",
                    "Nothing was sent: accept who receives your screen first.",
                );
            }
            first @ (Request::Ask { .. } | Request::Audio { .. }) => {
                emit(json!({"event": "opening"}));
                let opened = match open() {
                    Ok(o) => o,
                    Err(e) => {
                        refused = matches!(first, Request::Audio { .. });
                        error(&emit, "open", e);
                        continue;
                    }
                };
                let on_desktop = opened.on_desktop;
                let (client, created) = connect(cfg, opened)?;
                if !covered(&recipients(cfg, &created)) {
                    return Err("the brain now sends to a service you have not accepted; nothing was sent".into());
                }
                emit(json!({"event": "session", "session": created.session, "mode": cfg.mode.as_str()}));
                return Session::new(client, emit, on_desktop).serve(first, requests);
            }
            Request::Invalid(why) => error(&emit, "bad_request", why),
            // Nothing is running yet.
            Request::AudioEnd | Request::Stop => refused = false,
            Request::Confirm { .. } => {}
        }
    }
}

/// Opening can take minutes: the desktop asks which screen to share. A stop or
/// a quit pressed meanwhile is about everything before it, so none of that runs.
fn still_wanted(first: Request, later: impl Iterator<Item = Request>) -> Vec<Request> {
    let mut all: Vec<Request> = std::iter::once(first).chain(later).collect();
    if let Some(end) = all.iter().rposition(|r| matches!(r, Request::Stop | Request::Quit)) {
        all.drain(..end);
    }
    all
}

/// The open session, and whether a request is running in it.
struct Session<T: Transport> {
    client: Client<T>,
    emit: Emit,
    tasks: BTreeSet<String>,
    /// A request was sent and the brain has not started its task yet.
    waiting_until: Option<Instant>,
    last_frame: Option<Instant>,
    was_stopped: bool,
    last_log: String,
}

impl<T: Transport> Session<T> {
    fn new(mut client: Client<T>, emit: Emit, on_desktop: bool) -> Self {
        let out = emit.clone();
        client.set_command_observer(Box::new(move |c, point| {
            let point = point.filter(|_| on_desktop).map(|(x, y)| [x, y]);
            out(json!({"event": "command", "id": c.cmd_id, "line": c.line, "point": point}));
        }));
        Session {
            client,
            emit,
            tasks: BTreeSet::new(),
            waiting_until: None,
            last_frame: None,
            was_stopped: false,
            last_log: String::new(),
        }
    }

    fn serve(mut self, first: Request, requests: &Receiver<Request>) -> Result<(), String> {
        let mut waiting = still_wanted(first, requests.try_iter());
        loop {
            for request in std::mem::take(&mut waiting) {
                if !self.request(request)? {
                    return Ok(());
                }
            }
            self.step()?;
            match requests.recv_timeout(Duration::ZERO) {
                Ok(r) => waiting = std::iter::once(r).chain(requests.try_iter()).collect(),
                Err(RecvTimeoutError::Timeout) => {}
                Err(RecvTimeoutError::Disconnected) => return Ok(()),
            }
        }
    }

    /// False: the app quit.
    fn request(&mut self, request: Request) -> Result<bool, String> {
        match request {
            Request::Quit => return Ok(false),
            Request::Ask { text } => {
                self.begin()?;
                self.client.send_text(&text)?;
            }
            Request::Audio { pcm } => match from_hex(&pcm) {
                Some(pcm) => self.client.send_audio(&pcm)?,
                None => error(&self.emit, "bad_request", "audio is not hex"),
            },
            Request::AudioEnd => {
                self.begin()?;
                self.client.end_audio()?;
            }
            Request::Confirm { id, approved } => {
                let counted = self.client.answer_confirm(&id, approved)?;
                (self.emit)(json!({"event": "confirmed", "id": id, "approved": approved && counted}));
            }
            Request::Stop => {
                self.client.stop()?;
                self.was_stopped = true;
                self.waiting_until = None;
                (self.emit)(json!({"event": "stopped", "by": "app"}));
            }
            Request::Invalid(why) => error(&self.emit, "bad_request", why),
            Request::Consent { .. } => {}
        }
        Ok(true)
    }

    /// A new request from the user: it lifts an earlier Esc twice, and the
    /// model gets a fresh frame with it.
    fn begin(&mut self) -> Result<(), String> {
        self.client.poll_user()?; // an Esc pressed before this request is not about it
        self.client.resume();
        self.was_stopped = false;
        self.waiting_until = Some(Instant::now() + REQUEST_GRACE);
        self.frame()
    }

    fn busy(&self) -> bool {
        !self.tasks.is_empty() || self.waiting_until.is_some_and(|t| Instant::now() < t)
    }

    fn frame(&mut self) -> Result<(), String> {
        self.client.capture_once()?;
        self.last_frame = Some(Instant::now());
        Ok(())
    }

    fn step(&mut self) -> Result<(), String> {
        self.client.poll_user()?;
        if let Some(event) = self.client.pump(POLL)? {
            self.event(&event);
        }
        self.report();
        if self.client.stopped() && !self.was_stopped {
            self.was_stopped = true;
            self.waiting_until = None;
            (self.emit)(json!({"event": "stopped", "by": "escape"}));
        }
        if self.busy() && self.last_frame.is_none_or(|t| t.elapsed() >= FRAME_EVERY) {
            self.frame()?;
        }
        Ok(())
    }

    fn event(&mut self, event: &BrainEvent) {
        let out = match event {
            BrainEvent::Label(l) => json!({"event": "label", "label": l.label, "detail": l.detail}),
            BrainEvent::Say(s) => json!({"event": "say", "text": s.text}),
            BrainEvent::Error(e) => {
                self.waiting_until = None;
                json!({"event": "error", "code": e.code, "message": e.message})
            }
            BrainEvent::ConfirmRequest(r) => {
                json!({"event": "confirm", "id": r.confirm_id, "summary": r.summary, "seconds": r.countdown_s})
            }
            BrainEvent::TaskUpdated(t) => {
                let id = t.task_id.as_str().map_or_else(|| t.task_id.to_string(), str::to_string);
                self.waiting_until = None;
                if matches!(t.state.as_str(), "active" | "queued") {
                    self.tasks.insert(id.clone());
                } else {
                    self.tasks.remove(&id);
                }
                json!({"event": "task", "id": id, "state": t.state, "title": t.title})
            }
            _ => return,
        };
        (self.emit)(out);
    }

    /// Results and the session log, emptied as they are told: this session
    /// lasts as long as the app.
    fn report(&mut self) {
        for r in std::mem::take(&mut self.client.results) {
            (self.emit)(json!({"event": "result", "id": r.cmd_id, "ok": r.ok, "error": r.error}));
        }
        self.client.said.clear();
        self.client.labels.clear();
        for line in std::mem::take(&mut self.client.log) {
            if line != self.last_log {
                (self.emit)(json!({"event": "log", "text": line}));
                self.last_log = line;
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::fakes::FakeHandles;
    use crate::protocol::{encode, ev};
    use crate::safety::{UserEvent, UserEventKind};
    use crate::transport::{Incoming, MemTransport, mem_pair};
    use std::cell::RefCell;

    struct Rig {
        session: Session<MemTransport>,
        brain: MemTransport,
        events: Rc<RefCell<Vec<Value>>>,
        fakes: FakeHandles,
    }

    /// A started session on fakes. `keys` is what the user does, one poll each.
    fn rig(mode: Mode, mut keys: Vec<Vec<UserEvent>>) -> Rig {
        let (mine, mut brain) = mem_pair();
        let created = json!({"session": "s_1", "brain": "test"});
        brain
            .send_text(encode(ev::SESSION_CREATED, Some("s_1"), 0.0, 1, &created))
            .unwrap();
        let (backends, fakes) = fakes::backends(None);
        let mut cfg = ClientConfig::new("freefall-test/0.1");
        cfg.mode = mode;
        cfg.confirm = ConfirmPolicy::Ask;
        let mut client = Client::new(cfg, mine, backends);
        client.start(Duration::from_secs(1)).unwrap();
        client.set_user_monitor(Box::new(move || keys.pop().unwrap_or_default()));
        let events = Rc::new(RefCell::new(Vec::new()));
        let sink = events.clone();
        let emit: Emit = Rc::new(move |v| sink.borrow_mut().push(v));
        Rig {
            session: Session::new(client, emit, true),
            brain,
            events,
            fakes,
        }
    }

    impl Rig {
        fn say(&mut self, kind: &str, data: Value) {
            self.brain.send_text(encode(kind, Some("s_1"), 0.0, 1, &data)).unwrap();
            self.session.step().unwrap();
        }
        fn ask(&mut self, text: &str) {
            assert!(self.session.request(Request::Ask { text: text.into() }).unwrap());
        }
        /// The text messages the brain got, as (type, data); frames and audio as ("binary", kind).
        fn sent(&mut self) -> Vec<(String, Value)> {
            let mut out = Vec::new();
            while let Ok(Some(m)) = self.brain.recv(Duration::from_millis(1)) {
                match m {
                    Incoming::Text(t) => {
                        let v: Value = serde_json::from_str(&t).unwrap();
                        out.push((v["type"].as_str().unwrap().into(), v["data"].clone()));
                    }
                    Incoming::Binary(b) => out.push(("binary".into(), b[0].into())),
                    Incoming::Closed => break,
                }
            }
            out
        }
        fn told(&self, event: &str) -> Vec<Value> {
            let all = self.events.borrow();
            all.iter().filter(|v| v["event"] == event).cloned().collect()
        }
    }

    fn types(sent: &[(String, Value)]) -> Vec<&str> {
        sent.iter().map(|(t, _)| t.as_str()).collect()
    }

    fn esc() -> UserEvent {
        UserEvent {
            kind: UserEventKind::KeyDown { escape: true },
            tag: 0,
            t: 1.0,
        }
    }

    #[test]
    fn requests_parse_and_unknown_lines_are_named_not_fatal() {
        assert_eq!(
            parse(r#"{"cmd":"ask","text":"hi"}"#),
            Request::Ask { text: "hi".into() }
        );
        assert_eq!(parse(r#"{"cmd":"audio_end"}"#), Request::AudioEnd);
        assert!(matches!(parse(r#"{"cmd":"fly"}"#), Request::Invalid(_)));
        assert!(matches!(parse("{"), Request::Invalid(_)));
        let rx = read_requests(&b"{\"cmd\":\"stop\"}\n\n"[..]);
        assert_eq!(rx.recv().unwrap(), Request::Stop);
        assert_eq!(rx.recv().unwrap(), Request::Quit, "the app's end is a quit");
        assert_eq!(from_hex("00ff10"), Some(vec![0, 255, 16]));
        assert_eq!((from_hex("0"), from_hex("zz")), (None, None));
    }

    #[test]
    fn frames_go_out_only_while_a_request_runs() {
        let mut r = rig(Mode::DryRun, vec![]);
        r.session.step().unwrap();
        assert_eq!(*r.fakes.grabs.borrow(), 0, "an open session alone shares nothing");
        r.ask("open the report");
        assert_eq!(
            types(&r.sent())[1..],
            ["binary", "media.frame.meta", "input.text.append"]
        );
        r.say(ev::TASK_UPDATED, json!({"task_id": 1, "state": "active", "title": "t"}));
        assert!(r.session.busy());
        r.say(ev::TASK_UPDATED, json!({"task_id": 1, "state": "done", "title": "t"}));
        assert!(!r.session.busy());
        r.session.last_frame = None; // a frame would be due
        r.session.step().unwrap();
        assert_eq!(*r.fakes.grabs.borrow(), 1);
        assert_eq!(r.told("task")[1]["state"], "done");
    }

    #[test]
    fn a_confirmation_waits_for_the_person_and_only_its_own_answer_counts() {
        let mut r = rig(Mode::DryRun, vec![]);
        r.ask("send it");
        r.sent();
        r.say(
            ev::CONFIRM_REQUEST,
            json!({"confirm_id": "k_1", "summary": "press return (send)", "countdown_s": 60.0}),
        );
        assert_eq!(r.told("confirm")[0]["summary"], "press return (send)");
        assert!(!types(&r.sent()).contains(&"confirm.reply"), "no one answered yet");
        let answer = |id: &str, approved| Request::Confirm {
            id: id.into(),
            approved,
        };
        r.session.request(answer("k_0", true)).unwrap();
        assert!(r.sent().is_empty(), "a stale answer approves nothing");
        r.session.request(answer("k_1", true)).unwrap();
        let sent = r.sent();
        assert_eq!(sent[0].1, json!({"confirm_id": "k_1", "approved": true}));
        r.session.request(answer("k_1", true)).unwrap();
        assert!(r.sent().is_empty(), "one answer per question");
    }

    #[test]
    fn a_stop_closes_the_question_so_a_late_yes_does_nothing() {
        let mut r = rig(Mode::DryRun, vec![]);
        r.ask("send it");
        r.say(
            ev::CONFIRM_REQUEST,
            json!({"confirm_id": "k_1", "summary": "send", "countdown_s": 60.0}),
        );
        r.session.request(Request::Stop).unwrap();
        r.sent();
        let yes = Request::Confirm {
            id: "k_1".into(),
            approved: true,
        };
        r.session.request(yes).unwrap();
        assert!(r.sent().is_empty());
        // A command that was already on its way does not run either.
        let late = json!({"cmd_id": "c_9", "line": "click 10 10", "frame_seq": 1});
        r.say(ev::COMMANDS, json!({"cmds": [late]}));
        assert_eq!(r.told("result")[0]["ok"], false);
        assert_eq!(r.told("stopped"), [json!({"event": "stopped", "by": "app"})]);
        assert_eq!(r.told("confirmed")[0]["approved"], false);
    }

    #[test]
    fn a_stop_while_the_screen_dialog_is_open_sends_nothing() {
        let ask = |text: &str| Request::Ask { text: text.into() };
        let left = |later: Vec<Request>| still_wanted(ask("first"), later.into_iter());
        assert_eq!(left(vec![]), [ask("first")]);
        assert_eq!(left(vec![Request::Stop]), [Request::Stop]);
        assert_eq!(left(vec![Request::Quit]), [Request::Quit]);
        assert_eq!(left(vec![Request::Stop, ask("second")]), [Request::Stop, ask("second")]);

        let r = rig(Mode::DryRun, vec![]);
        let (
            Rig {
                session,
                brain,
                events,
                fakes,
            },
            (tx, rx),
        ) = (r, channel());
        tx.send(Request::Stop).unwrap();
        tx.send(Request::Quit).unwrap();
        session.serve(ask("first"), &rx).unwrap();
        assert_eq!(*fakes.grabs.borrow(), 0, "no frame");
        drop((brain, events));
    }

    /// A brain on loopback that answers the connection check, then goes.
    fn check_only_brain() -> String {
        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let url = format!("ws://{}/v1/session", listener.local_addr().unwrap());
        std::thread::spawn(move || {
            let (stream, _) = listener.accept().unwrap();
            let mut ws = tungstenite::accept(stream).unwrap();
            let created = json!({"session": "s_1", "brain": "test", "provider": "fake:demo", "voice_local": true});
            ws.read().unwrap();
            ws.send(encode(ev::SESSION_CREATED, Some("s_1"), 0.0, 1, &created).into())
                .unwrap();
            while ws.read().is_ok() {}
        });
        url
    }

    #[test]
    fn speech_asks_for_the_screen_once_when_the_dialog_is_cancelled() {
        let cfg = Config {
            client_name: "freefall-test/0.1".into(),
            brain: check_only_brain(),
            mode: Mode::DryRun,
            app_name: None,
        };
        let talk = || Request::Audio { pcm: "0102".into() };
        let (tx, rx) = channel();
        for r in [talk(), talk(), talk(), Request::AudioEnd, talk(), Request::Quit] {
            tx.send(r).unwrap();
        }
        let events = Rc::new(RefCell::new(Vec::new()));
        let sink = events.clone();
        let mut asked = 0;
        let mut open = || {
            asked += 1;
            Err("the dialog was cancelled".to_string())
        };
        run(&cfg, None, &mut open, &rx, Rc::new(move |v| sink.borrow_mut().push(v))).unwrap();
        assert_eq!(asked, 2, "once per recording");
        let errors = events.borrow().iter().filter(|v| v["event"] == "error").count();
        assert_eq!(errors, 2);
    }

    #[test]
    fn esc_twice_stops_until_the_users_next_request() {
        let mut r = rig(Mode::DryRun, vec![vec![], vec![esc(), esc()], vec![]]);
        r.ask("go");
        r.sent();
        r.session.step().unwrap();
        assert_eq!(r.told("stopped"), [json!({"event": "stopped", "by": "escape"})]);
        let sent = r.sent();
        assert_eq!(sent[0].1["scope"], "escape");
        // What the brain still sends does not run and lifts nothing.
        r.say(
            ev::COMMANDS,
            json!({"cmds": [{"cmd_id": "c_1", "line": "click 10 10", "frame_seq": 1}]}),
        );
        assert_eq!(r.told("result")[0]["ok"], false);
        assert!(r.session.client.stopped());
        r.ask("something else");
        assert!(!r.session.client.stopped());
        assert_eq!(r.told("stopped").len(), 1);
    }

    #[test]
    fn a_command_is_told_with_its_global_point_before_its_result() {
        let mut r = rig(Mode::DryRun, vec![]);
        r.ask("click");
        let click = json!({"cmd_id": "c_1", "line": "click 640 400", "frame_seq": 1, "target": {"x": 640, "y": 400}});
        r.say(ev::COMMANDS, json!({"cmds": [click]}));
        let order: Vec<String> = r
            .events
            .borrow()
            .iter()
            .map(|v| v["event"].as_str().unwrap().to_string())
            .collect();
        assert_eq!(order, ["command", "result"]);
        let point = r.told("command")[0]["point"].clone();
        let near = |v: &Value, want: f64| (v.as_f64().unwrap() - want).abs() <= 1.0;
        assert!(near(&point[0], 640.0) && near(&point[1], 400.0), "{point}");
        assert!(r.fakes.posted.borrow().is_empty(), "dry-run posts nothing");
    }

    #[test]
    fn talk_sends_the_audio_then_its_end_with_a_fresh_frame() {
        let mut r = rig(Mode::DryRun, vec![]);
        r.session.request(Request::Audio { pcm: "0102".into() }).unwrap();
        r.session.request(Request::AudioEnd).unwrap();
        let sent = r.sent();
        assert_eq!(
            types(&sent)[1..],
            ["binary", "binary", "media.frame.meta", "input.audio.end"]
        );
        assert_eq!((&sent[1].1, &sent[2].1), (&json!(2), &json!(1)), "audio, then a frame");
        // "No speech heard": nothing runs, so frames stop.
        r.say(ev::ERROR, json!({"code": "audio", "message": "No speech heard"}));
        assert!(!r.session.busy());
        assert_eq!(r.told("error")[0]["message"], "No speech heard");
    }
}
