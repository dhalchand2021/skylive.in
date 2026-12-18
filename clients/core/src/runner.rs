//! The command line both client binaries share.
//!
//! ```text
//! freefall-windows --fake [--brain ws://127.0.0.1:8765/v1/session] [--text "..." | --voice]
//!                  [--mode dry-run|background|drive] [--private NAME] [--seconds N]
//! ```
//!
//! Dry-run is the default. `--fake` uses the fake backends (fixture frame,
//! scripted accessibility tree, input recorder, a synthesized tone as the
//! microphone): nothing on this machine is captured or touched. Without
//! `--fake` the OS backends are used once they exist. A headless client
//! denies every confirmation.
//!
//! `--voice` records the request instead of taking it as text: the
//! microphone the OS crate passes in [`RunHooks::voice`] runs until the user
//! ends the recording, the source ends or the brain's limit
//! ([`audio::MAX_SECONDS`]) is reached; then `input.audio.end` and the brain
//! transcribes it and starts the task. Esc twice while recording drops the
//! recording (no `input.audio.end`) and stops everything.

use std::time::{Duration, Instant};

use crate::audio::{self, Mic, Recorder};
use crate::backend::Backends;
use crate::consent;
use crate::disclosure;
use crate::fakes;
use crate::owner;
use crate::privacy::{CaptureScope, TargetBinding, private_display};
use crate::protocol::{BrainEvent, DEFAULT_BRAIN_URL, Mode};
use crate::session::{ANOTHER_FREEFALL, Client, ClientConfig, UserMonitor};
use crate::transport::{Transport, WsTransport};

#[derive(Debug, Clone, PartialEq)]
pub struct Args {
    pub brain: String,
    pub text: Option<String>,
    pub mode: Mode,
    pub private: Option<String>,
    pub fake: bool,
    pub seconds: u64,
    /// Accept the recipients the run names without being asked (real runs
    /// ask in the terminal before the first frame).
    pub yes: bool,
    /// Record the request from the microphone instead of `--text`.
    pub voice: bool,
}

const CLIENT_FLAGS: &[&str] = &[
    "--brain",
    "--text",
    "--voice",
    "--mode",
    "--private",
    "--seconds",
    "--fake",
    "--yes",
    "--help",
    "-h",
];

pub fn parse_args(args: &[String]) -> Result<Args, String> {
    let mut a = Args {
        brain: DEFAULT_BRAIN_URL.into(),
        text: None,
        mode: Mode::DryRun,
        private: None,
        fake: false,
        seconds: 30,
        yes: false,
        voice: false,
    };
    let mut it = args.iter();
    while let Some(flag) = it.next() {
        // A missing value must never consume --fake and select the real desktop.
        let mut value = || match it.next() {
            Some(v) if flag == "--text" && v.trim().is_empty() => Err("--text needs a non-empty request".into()),
            Some(v) if !v.trim().is_empty() && !CLIENT_FLAGS.contains(&v.as_str()) => Ok(v.clone()),
            _ => Err(format!("{flag} needs a value")),
        };
        match flag.as_str() {
            "--brain" => a.brain = value()?,
            "--text" => a.text = Some(value()?),
            "--mode" => a.mode = Mode::parse(&value()?).ok_or("mode is dry-run, background, guide or drive")?,
            "--private" => a.private = Some(value()?),
            "--seconds" => a.seconds = value()?.parse().map_err(|_| "seconds must be a number")?,
            "--fake" => a.fake = true,
            "--yes" => a.yes = true,
            "--voice" => a.voice = true,
            "--help" | "-h" => return Err(USAGE.into()),
            other => return Err(format!("unknown argument {other}\n{USAGE}")),
        }
    }
    // TODO(drive): drive stays refused until (1) a consent flow exists and
    // (2) the drive fixes from the #55 review have run on a real Windows
    // desktop: held keys left out of the modifier guard and released on Esc
    // twice, takeover, a cut-short SendInput and exit (plan::Held,
    // Input::release_all, Client's Drop); takeover firing while a batch runs
    // (Client::poll_user before every command); drive points and keys
    // refused outside the target in Private mode (keys::require_on_target).
    // All are built and tested with fakes; none has run on Windows yet.
    if a.mode == Mode::Drive {
        return Err("drive mode needs the app's consent flow, which this headless client does not have".into());
    }
    // Background acts only on a bound app, and only --private binds one: a full
    // screen session would answer every acting line with no_target_app (#1155).
    if a.mode == Mode::Background && a.private.is_none() {
        return Err("background mode acts on one app: add --private APP, for example --private notepad".into());
    }
    if a.voice && a.text.is_some() {
        return Err("--text and --voice are two ways to make one request: pick one".into());
    }
    Ok(a)
}

pub const USAGE: &str = "usage: [--fake] [--brain URL] [--text TEXT | --voice] [--mode dry-run|background|guide] [--private NAME] [--seconds N] [--yes]";

/// The fake app instance `--private` binds to in fake runs.
pub const FAKE_TARGET: TargetBinding = TargetBinding {
    pid: 4242,
    start_time: 1,
};
const TASK_TIMEOUT: &str = "timed out before the task ended";
/// Brain errors that refuse the request itself: the model has no key, or a
/// scripted demo model was asked to act outside dry-run.
const REFUSED_REQUEST: [&str; 2] = ["missing_key", "dry_run_only"];
/// What a run without `--text` prints: it captured nothing.
pub const NO_SCREEN_SENT: &str = "connected, no screen sent (no --text: connection check only)";
/// Printed for a brain this launch did not start: it holds no token we
/// gave it, so it cannot prove what it is.
pub const NOT_VERIFIED: &str = "brain not verified: this launch did not start the brain";

/// The binaries' exit code for a run: 0 when the task finished (or there was
/// no task, only a connection check), 3 when another Freefall's brain refused
/// the run, 1 with the reason on stderr otherwise.
/// Lines already went to stdout, so a failed task still shows its results.
pub fn exit_code(result: Result<(), String>) -> i32 {
    match result {
        Ok(()) => 0,
        Err(e) => {
            eprintln!("error: {e}");
            if e.starts_with(ANOTHER_FREEFALL) {
                ANOTHER_FREEFALL_EXIT
            } else {
                1
            }
        }
    }
}

/// The exit code when another Freefall's brain refused this run: the Start
/// menu entry tells the user to close that Freefall instead of starting a
/// second brain that cannot get the port.
pub const ANOTHER_FREEFALL_EXIT: i32 = 3;

pub fn main(client_name: &str, real: fn() -> Result<Backends, String>) -> i32 {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let a = match parse_args(&args) {
        Ok(a) => a,
        Err(e) => {
            eprintln!("{e}");
            return 2;
        }
    };
    let backends = if a.fake {
        fakes::backends(a.private.as_ref().map(|_| FAKE_TARGET)).0
    } else {
        match real() {
            Ok(b) => b,
            Err(e) => {
                eprintln!("{e}");
                return 2;
            }
        }
    };
    let mut hooks = RunHooks::fake();
    if !a.fake {
        hooks.consent = Some(consent::Gate::terminal(a.yes));
    }
    exit_code(run_with_output(client_name, &a, backends, hooks, |line| {
        println!("{line}")
    }))
}

/// A microphone for `--voice`, and how the user says the request is complete.
pub struct Voice {
    pub mic: Box<dyn Mic>,
    /// Polled while recording: true once the user ended the recording
    /// (Linux: Enter in the terminal).
    pub done: Box<dyn FnMut() -> bool>,
    /// How to end it, shown when recording starts ("press Enter to send").
    pub prompt: String,
}

impl Voice {
    /// The `--fake` microphone: 1.5 s of a 440 Hz tone at 48 kHz stereo
    /// (so conversion runs), ended by the source itself.
    pub fn fake() -> Self {
        let format = audio::MicFormat {
            rate: 48_000,
            channels: 2,
        };
        Voice {
            mic: Box::new(fakes::FakeMic::tone(format, 1.5, 440.0)),
            done: Box::new(|| false),
            prompt: "fake microphone: 1.5 s of a tone".into(),
        }
    }
}

/// What an OS binary adds to [`run`]: the real Private-mode target, the
/// user-input monitor (low-level hooks on Windows) and the microphone.
pub struct RunHooks {
    /// The app instance `--private NAME` binds to.
    pub target: TargetBinding,
    /// User input from the OS monitor. The session owns it and polls it
    /// between brain messages and before every command (Esc twice stops
    /// everything, other input takes over).
    pub user_events: UserMonitor,
    /// The consent step before the first frame. None only for `--fake`
    /// runs, which send the fixture frame, never this computer's screen.
    pub consent: Option<consent::Gate>,
    /// The owner token of the brain this run started itself (Windows starts
    /// the bundled brain). None: the token a launcher put in the environment
    /// for this brain URL, if any (`owner::from_env`).
    pub owner_token: Option<String>,
    /// The microphone for `--voice`; None where the client has no capture.
    pub voice: Option<Voice>,
}

impl RunHooks {
    /// The hooks of a `--fake` run: the fake target, no user input and the
    /// fake microphone.
    pub fn fake() -> Self {
        RunHooks {
            target: FAKE_TARGET,
            user_events: Box::new(Vec::new),
            consent: None,
            owner_token: None,
            voice: None,
        }
    }
}

/// Connect, send one request, answer the brain until the task ends or time is up.
/// A timeout or a task the brain stopped is an error; its lines are dropped
/// (the binaries use [`run_with_output`], which prints them first).
pub fn run(client_name: &str, a: &Args, backends: Backends) -> Result<Vec<String>, String> {
    run_with(client_name, a, backends, RunHooks::fake())
}

/// [`run`] with a real target and a user-input monitor.
pub fn run_with(client_name: &str, a: &Args, backends: Backends, hooks: RunHooks) -> Result<Vec<String>, String> {
    let mut lines = Vec::new();
    run_with_output(client_name, a, backends, hooks, |line| lines.push(line))?;
    Ok(lines)
}

/// [`run_with`] that hands each line to `output` as it comes, so command
/// results and replies stay visible even when the task fails.
pub fn run_with_output(
    client_name: &str,
    a: &Args,
    backends: Backends,
    mut hooks: RunHooks,
    mut output: impl FnMut(String),
) -> Result<(), String> {
    // Don't submit a task the client would abandon at once.
    if (a.text.is_some() || a.voice) && a.seconds == 0 {
        return Err(TASK_TIMEOUT.into());
    }
    // Avoid generating a synthetic recording on every connection check.
    let voice = hooks.voice.or_else(|| (a.voice && a.fake).then(Voice::fake));
    if a.voice && voice.is_none() {
        return Err("this client cannot record the microphone yet; use --text".into());
    }
    let mut cfg = ClientConfig::new(client_name);
    // A brain this launch started proves its token before anything is sent
    // (Session::start fails otherwise); any other brain is named unverified.
    cfg.owner_token = hooks.owner_token.clone().or_else(|| owner::from_env(&a.brain));
    let verified = cfg.owner_token.is_some();
    cfg.mode = a.mode;
    if let Some(name) = &a.private {
        // Select once. Capture still checks the bound instance on every frame.
        let display = if cfg.platform.as_deref() == Some("windows") {
            match backends.capture.displays().as_slice() {
                [] => return Err("no display".into()),
                [only] => only.id,
                displays => private_display(hooks.target, displays, &backends.capture.windows())
                    .ok_or_else(|| format!("no visible window of {name:?} on any display"))?,
            }
        } else if cfg.platform.as_deref() == Some("linux") {
            let displays = backends.capture.displays();
            match displays.as_slice() {
                [] => return Err("no display".into()),
                [only] => only.id,
                _ => private_display(hooks.target, &displays, &backends.capture.placement_windows())
                    .unwrap_or(displays[0].id),
            }
        } else {
            1
        };
        cfg.scope = CaptureScope::Private {
            display,
            binding: hooks.target,
            name: name.clone(),
        };
    }
    let wait_for_paint = cfg.platform.as_deref() == Some("linux") && a.private.is_some();
    let t = WsTransport::connect(&a.brain, Duration::from_secs(5))?;
    let mut c = Client::new(cfg, t, backends);
    c.set_user_monitor(hooks.user_events);
    let created = c.start(Duration::from_secs(5))?;
    output(format!("session {} with {}", created.session, created.brain));
    if verified {
        output("brain verified: it is the brain this launch started".into());
    } else {
        output(format!("{NOT_VERIFIED} at {}", a.brain));
    }
    output(disclosure::line(&created, &disclosure::env_base_url));
    // No request, no frame: a bare launch (the Linux menu entry, the Windows
    // Start menu check) only checks the connection and sends no frame. The
    // binaries give such a run the fake backends, so no screen backend (on
    // Wayland, the screen-share dialog) is even opened.
    if a.text.is_none() && !a.voice {
        output(NO_SCREEN_SENT.into());
        return Ok(());
    };
    // Real runs: the user accepts the recipients before the first frame.
    if let Some(gate) = &mut hooks.consent {
        if a.voice {
            output("Voice request: microphone audio goes to the brain for transcription after consent.".into());
        }
        // A brain on another machine receives the screen itself.
        let mut recipients = disclosure::recipients(&created, &disclosure::env_base_url);
        recipients.extend(disclosure::brain_recipient(&a.brain));
        gate.check(&recipients, &mut output)?;
    }
    let sent = if wait_for_paint {
        first_frame(&mut c, FIRST_FRAME.min(Duration::from_secs(a.seconds)), Instant::now())?
    } else {
        c.capture_once()?
    };
    if c.stopped() {
        output("stopped: Esc pressed twice".into());
        return Ok(());
    }
    for line in log_lines("capture", c.log.drain(..)) {
        output(line);
    }
    if !sent {
        // A refused first capture (Private-mode plan or guard) used to leave
        // no trace: the run exited 0 with nothing on screen (#793).
        output("first capture sent no frame".into());
        if wait_for_paint {
            return Err("private target did not repaint in time, no request sent".into());
        }
    }
    if let Some(text) = &a.text {
        c.send_text(text)?;
    } else if let Some(mut v) = voice {
        let rec = Recorder::start(v.mic).map_err(|e| format!("microphone: {e}"))?;
        output(format!("recording: {}", v.prompt));
        match record(&mut c, rec, &mut v.done)? {
            Recorded::Sent { seconds, full } => {
                output(format!(
                    "sent {seconds:.1} s of audio{}",
                    if full { " (recording limit)" } else { "" }
                ));
                c.capture_once()?;
            }
            Recorded::Dropped => {
                output("stopped: recording cancelled".into());
                return Ok(());
            }
        }
    }
    let start = Instant::now();
    let outcome = wait_for_task(&mut c, Duration::from_secs(a.seconds), a.voice, || start.elapsed());
    // Exit: let go of anything the agent still holds (the Drop does it too,
    // for error paths; this one reports what was released).
    let released = c.release_input();
    for r in &c.results {
        output(format!(
            "{} ok={} {}",
            r.cmd_id,
            r.ok,
            r.error.as_deref().unwrap_or_default()
        ));
    }
    for s in &c.said {
        output(format!("say: {s}"));
    }
    if c.stopped() {
        output("stopped: Esc pressed twice".into());
    }
    if !released.is_empty() {
        output(format!("released: {}", released.join(", ")));
    }
    // Windows Background input refusals, one hint per command (public #900).
    for hint in c.refusal_hints() {
        output(hint);
    }
    // The rest of the session log: capture refusals, brain errors,
    // confirmations and release failures (public #907, #806).
    for line in log_lines("log", c.log.drain(..)) {
        output(line);
    }
    outcome
}

/// Session log lines for the terminal, each with `prefix`. A run whose
/// target stays hidden logs the same refusal on every capture, so repeats
/// in a row print once with a count.
pub fn log_lines(prefix: &str, log: impl IntoIterator<Item = String>) -> Vec<String> {
    let mut runs: Vec<(String, usize)> = Vec::new();
    for line in log {
        match runs.last_mut() {
            Some((last, n)) if *last == line => *n += 1,
            _ => runs.push((line, 1)),
        }
    }
    runs.into_iter()
        .map(|(line, n)| match n {
            1 => format!("{prefix}: {line}"),
            n => format!("{prefix}: {line} (x{n})"),
        })
        .collect()
}

/// How long a run waits for its first frame before it sends the task. Private
/// mode sends no frame until the target has repainted since it was redirected.
const FIRST_FRAME: Duration = Duration::from_secs(3);

/// Send the first frame, and its element table, before the task.
///
/// The brain starts the first turn on the first frame after the task, and
/// waits briefly for that frame's element table only once it has had a table.
/// A task sent before any frame would plan from the screenshot alone:
/// coordinates, which background mode on Linux refuses.
fn first_frame<T: Transport>(c: &mut Client<T>, budget: Duration, start: Instant) -> Result<bool, String> {
    loop {
        c.poll_user()?;
        if c.capture_once()? {
            return Ok(true);
        }
        let left = budget.saturating_sub(start.elapsed());
        if c.stopped() || left.is_zero() {
            return Ok(false);
        }
        c.pump(left.min(Duration::from_millis(100)))?;
    }
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Recorded {
    /// The chunks and `input.audio.end` went out.
    Sent { seconds: f64, full: bool },
    /// Esc twice: the recording stopped and `input.audio.end` was not sent.
    Dropped,
}

/// Stream the recording to the brain in 40 ms chunks until the user ends it
/// (`done`), the source ends or the brain's limit is reached, then send
/// `input.audio.end`. The user monitor is polled between reads, so Esc twice
/// stops the microphone at once. The microphone is closed on every way out.
pub fn record<T: Transport>(
    c: &mut Client<T>,
    mut rec: Recorder,
    done: &mut dyn FnMut() -> bool,
) -> Result<Recorded, String> {
    let mut full = false;
    let started = Instant::now();
    loop {
        c.poll_user()?;
        if c.stopped() {
            rec.finish(); // the tail is dropped with the rest
            return Ok(Recorded::Dropped);
        }
        if done() || started.elapsed() >= Duration::from_secs(audio::MAX_SECONDS as u64) {
            break;
        }
        let read = rec
            .read(Duration::from_millis(50))
            .map_err(|e| format!("microphone: {e}"))?;
        for chunk in &read.chunks {
            c.send_audio(chunk)?;
        }
        if read.ended {
            full = read.full;
            break;
        }
    }
    // A cancellation can arrive while the final read is blocked.
    c.poll_user()?;
    if c.stopped() {
        rec.finish();
        return Ok(Recorded::Dropped);
    }
    if let Some(tail) = rec.finish() {
        c.send_audio(&tail)?;
    }
    c.end_audio()?;
    Ok(Recorded::Sent {
        seconds: rec.samples() as f64 / audio::RATE as f64,
        full,
    })
}

/// Answer the brain until the task ends. `Ok` when it is done or the user
/// pressed Esc twice (their own stop, reported as a line); an error when the
/// brain stopped it or `budget` ran out. Polls take the remaining budget, so a
/// huge `--seconds` never overflows an `Instant`. After a recording (`voice`),
/// an `audio` error before any task (no speech heard, transcription failed)
/// ends the wait with the brain's message: no task will start.
fn wait_for_task<T: Transport>(
    c: &mut Client<T>,
    budget: Duration,
    voice: bool,
    mut elapsed: impl FnMut() -> Duration,
) -> Result<(), String> {
    let mut last_frame = Duration::ZERO;
    let mut task_seen = false;
    loop {
        let remaining = budget.saturating_sub(elapsed());
        if remaining.is_zero() {
            break;
        }
        c.poll_user()?;
        if c.stopped() {
            return Ok(());
        }
        let event = c.pump(remaining.min(Duration::from_millis(100)))?;
        if c.stopped() {
            return Ok(()); // Esc twice while a batch ran
        }
        match event {
            Some(BrainEvent::TaskUpdated(t)) => {
                task_seen = true;
                match t.state.as_str() {
                    "done" => return Ok(()),
                    "stopped" => return Err("task stopped".into()),
                    _ => {}
                }
            }
            Some(BrainEvent::Error(e)) if voice && !task_seen && e.code.starts_with("audio") => {
                return Err(format!("{}: {}", e.code, e.message));
            }
            // The brain refused the request before any task existed: no task
            // will ever end, so stop now with its words instead of waiting
            // out --seconds and saying "timed out".
            Some(BrainEvent::Error(e)) if REFUSED_REQUEST.contains(&e.code.as_str()) => return Err(e.message),
            _ => {}
        }
        // A read can cross both the refresh interval and the task timeout.
        let now = elapsed();
        if now >= budget {
            break;
        }
        if now.saturating_sub(last_frame) >= Duration::from_secs(1) {
            c.capture_once()?;
            last_frame = elapsed();
        }
    }
    Err(TASK_TIMEOUT.into())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn log_lines_prefix_each_line_and_count_repeats() {
        // public #907: a hidden Private-mode target logs one refusal per
        // capture; the exit print says it once with a count.
        let log = [
            "no frame: NoTargetWindow",
            "no frame: NoTargetWindow",
            "brain error x: y",
            "no frame: NoTargetWindow",
        ];
        assert_eq!(
            log_lines("log", log.map(String::from)),
            [
                "log: no frame: NoTargetWindow (x2)",
                "log: brain error x: y",
                "log: no frame: NoTargetWindow",
            ]
        );
        assert!(log_lines("capture", Vec::new()).is_empty());
    }

    #[test]
    fn a_session_with_an_owner_token_needs_the_brains_matching_proof() {
        use crate::protocol::{encode, ev};
        use crate::transport::{Incoming, mem_pair};
        use serde_json::{Value, json};

        let token = "k".repeat(64);
        // `answer`: what the brain puts in owner_proof for the nonce it got.
        let start = |answer: fn(&str, &str) -> Option<String>| {
            let (transport, mut brain) = mem_pair();
            let brain_token = token.clone();
            let brain_side = std::thread::spawn(move || {
                let Ok(Some(Incoming::Text(create))) = brain.recv(Duration::from_secs(5)) else {
                    panic!("no session.create");
                };
                let create: Value = serde_json::from_str(&create).unwrap();
                let data = &create["data"];
                let nonce = data["owner_nonce"].as_str().unwrap().to_string();
                assert_eq!(nonce.len(), 64);
                assert_eq!(
                    data["owner_proof"].as_str().unwrap(),
                    owner::proof(&brain_token, owner::Role::App, &nonce),
                    "the client proves the token, never sends it"
                );
                assert!(!create.to_string().contains(&brain_token));
                let mut created = json!({"session": "s_1", "brain": "test"});
                if let Some(p) = answer(&brain_token, &nonce) {
                    created["owner_proof"] = p.into();
                }
                brain
                    .send_text(encode(ev::SESSION_CREATED, Some("s_1"), 0.0, 1, &created))
                    .unwrap();
            });
            let mut cfg = ClientConfig::new("test");
            cfg.owner_token = Some(token.clone());
            let mut c = Client::new(cfg, transport, fakes::backends(None).0);
            let result = c.start(Duration::from_secs(5)).map(|_| ());
            brain_side.join().unwrap();
            result
        };
        assert_eq!(start(|t, n| Some(owner::proof(t, owner::Role::Brain, n))), Ok(()));
        let not_ours = Err(crate::session::NOT_OURS.to_string());
        assert_eq!(start(|_, _| None), not_ours, "a brain without the token");
        // The app's proof sent back (a replay) is not the brain's.
        assert_eq!(start(|t, n| Some(owner::proof(t, owner::Role::App, n))), not_ours);
    }

    #[test]
    fn nothing_the_brain_sends_before_its_proof_is_acted_on() {
        use crate::protocol::{encode, ev};
        use crate::transport::{Incoming, mem_pair};
        use serde_json::{Value, json};

        let token = "k".repeat(64);
        let (transport, mut brain) = mem_pair();
        let brain_token = token.clone();
        let brain_side = std::thread::spawn(move || {
            let Ok(Some(Incoming::Text(create))) = brain.recv(Duration::from_secs(5)) else {
                panic!("no session.create");
            };
            let create: Value = serde_json::from_str(&create).unwrap();
            let nonce = create["data"]["owner_nonce"].as_str().unwrap().to_string();
            // Before session.created: a click, an element query and a
            // confirmation. A brain that is not ours must not get any of them run.
            let click = json!({"cmds": [{"cmd_id": "c_1", "line": "click 10 10", "mode": "background"}]});
            brain
                .send_text(encode(ev::COMMANDS, Some("s_1"), 0.0, 1, &click))
                .unwrap();
            let query = json!({"query_id": "q_1"});
            brain
                .send_text(encode(ev::AX_QUERY, Some("s_1"), 0.0, 2, &query))
                .unwrap();
            let confirm = json!({"confirm_id": "k_1", "summary": "send it", "countdown_s": 5.0});
            brain
                .send_text(encode(ev::CONFIRM_REQUEST, Some("s_1"), 0.0, 3, &confirm))
                .unwrap();
            let proof = owner::proof(&brain_token, owner::Role::Brain, &nonce);
            let created = json!({"session": "s_1", "brain": "test", "owner_proof": proof});
            brain
                .send_text(encode(ev::SESSION_CREATED, Some("s_1"), 0.0, 4, &created))
                .unwrap();
            // Everything the client sent after its session.create.
            let mut sent = Vec::new();
            while let Ok(Some(Incoming::Text(t))) = brain.recv(Duration::from_millis(300)) {
                sent.push(t);
            }
            sent
        });
        let (backends, h) = fakes::backends(Some(FAKE_TARGET));
        let mut cfg = ClientConfig::new("test");
        cfg.owner_token = Some(token);
        cfg.mode = Mode::Background;
        cfg.confirm = crate::safety::ConfirmPolicy::Approve;
        let mut c = Client::new(cfg, transport, backends);
        let created = c.start(Duration::from_secs(5)).unwrap();
        assert_eq!(created.session, "s_1");
        drop(c);
        let sent = brain_side.join().unwrap();
        assert!(sent.is_empty(), "nothing went back to the brain: {sent:?}");
        assert!(h.posted.borrow().is_empty(), "no input was posted");
        assert!(h.ax_reads.borrow().is_empty(), "no element table was read");
    }

    #[test]
    fn a_brain_that_serves_another_freefall_is_named_plainly() {
        use crate::session::ANOTHER_FREEFALL;
        assert_eq!(exit_code(Err(ANOTHER_FREEFALL.into())), ANOTHER_FREEFALL_EXIT);
        assert_eq!(exit_code(Err("cannot reach the brain: refused".into())), 1);
    }

    fn s(v: &[&str]) -> Vec<String> {
        v.iter().map(|x| x.to_string()).collect()
    }

    /// What a stub brain received: frames, and the kinds of text messages.
    struct Received {
        frames: usize,
        kinds: Vec<String>,
    }

    /// A WebSocket brain on a free loopback port that answers
    /// `session.created` with `created` and ends any task at once.
    fn stub_brain(created: serde_json::Value) -> (String, std::thread::JoinHandle<Received>) {
        use crate::protocol::{encode, ev};
        use tungstenite::Message;

        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let url = format!("ws://{}/v1/session", listener.local_addr().unwrap());
        let handle = std::thread::spawn(move || {
            let (stream, _) = listener.accept().unwrap();
            stream.set_read_timeout(Some(Duration::from_secs(10))).unwrap();
            let mut ws = tungstenite::accept(stream).unwrap();
            let mut got = Received {
                frames: 0,
                kinds: Vec::new(),
            };
            while let Ok(msg) = ws.read() {
                match msg {
                    Message::Binary(_) => got.frames += 1,
                    Message::Text(text) => {
                        let v: serde_json::Value = serde_json::from_str(&text).unwrap();
                        let kind = v["type"].as_str().unwrap_or_default().to_string();
                        let reply = match kind.as_str() {
                            ev::SESSION_CREATE => Some(encode(ev::SESSION_CREATED, Some("s_1"), 0.0, 1, &created)),
                            ev::INPUT_TEXT_APPEND => {
                                let task = serde_json::json!({"task_id": 1, "state": "done", "title": "t"});
                                Some(encode(ev::TASK_UPDATED, Some("s_1"), 1.0, 2, &task))
                            }
                            _ => None,
                        };
                        got.kinds.push(kind);
                        if let Some(reply) = reply {
                            ws.send(Message::text(reply)).unwrap();
                        }
                    }
                    Message::Close(_) => break,
                    _ => {}
                }
            }
            got
        });
        (url, handle)
    }

    fn anthropic_brain() -> serde_json::Value {
        serde_json::json!({
            "session": "s_1", "brain": "freefall/0.2",
            "provider": "anthropic:claude-sonnet-5", "decider": "local", "stt": "off", "voice_local": false
        })
    }

    /// The hooks of a real run, with a consent gate that answers `answers`
    /// in order and records each question.
    fn real_hooks(
        path: &std::path::Path,
        answers: &[Option<&str>],
    ) -> (RunHooks, std::rc::Rc<std::cell::RefCell<Vec<String>>>) {
        let asked = std::rc::Rc::new(std::cell::RefCell::new(Vec::new()));
        let log = asked.clone();
        let mut answers: Vec<Option<String>> = answers.iter().rev().map(|a| a.map(String::from)).collect();
        let gate = consent::Gate::new(
            Some(path.to_path_buf()),
            false,
            Box::new(move |q: &str| {
                log.borrow_mut().push(q.to_string());
                answers.pop().flatten()
            }),
        );
        let hooks = RunHooks {
            consent: Some(gate),
            ..RunHooks::fake()
        };
        (hooks, asked)
    }

    fn consent_file(name: &str) -> std::path::PathBuf {
        let dir = std::env::temp_dir().join(format!("freefall-runner-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        dir.join(consent::FILE)
    }

    #[test]
    fn a_bare_launch_connects_and_sends_no_frame() {
        // The Linux menu entry runs `freefall` with no arguments: it used to
        // send one full-screen frame before looking at --text.
        let (url, brain) = stub_brain(anthropic_brain());
        let a = parse_args(&s(&["--brain", &url])).unwrap();
        let path = consent_file("bare");
        let (hooks, asked) = real_hooks(&path, &[]);
        let mut out = Vec::new();
        run_with_output("test", &a, fakes::backends(None).0, hooks, |l| out.push(l)).unwrap();
        let got = brain.join().unwrap();
        assert_eq!(got.frames, 0, "{out:?}");
        assert_eq!(got.kinds, [crate::protocol::ev::SESSION_CREATE]);
        assert!(
            out.iter().any(|l| l.starts_with("connected, no screen sent")),
            "{out:?}"
        );
        assert!(asked.borrow().is_empty(), "nothing to consent to");
    }

    #[test]
    fn a_real_run_names_the_recipients_and_waits_for_a_yes_before_the_first_frame() {
        let path = consent_file("ask");
        let args = |url: &str| parse_args(&s(&["--brain", url, "--text", "hi", "--seconds", "5"])).unwrap();

        // No one answers (no terminal): no frame, no request.
        let (url, brain) = stub_brain(anthropic_brain());
        let (hooks, asked) = real_hooks(&path, &[None]);
        let err = run_with_output("test", &args(&url), fakes::backends(None).0, hooks, |_| {}).unwrap_err();
        let got = brain.join().unwrap();
        assert!(err.starts_with("no screen sent"), "{err}");
        assert_eq!(got.frames, 0);
        assert_eq!(got.kinds, [crate::protocol::ev::SESSION_CREATE]);
        assert!(asked.borrow()[0].contains("to Anthropic"), "{:?}", asked.borrow());
        assert!(!path.exists());

        // Enter: the frame and the request go out, and the yes is kept.
        let (url, brain) = stub_brain(anthropic_brain());
        let (hooks, _) = real_hooks(&path, &[Some("\n")]);
        let mut out = Vec::new();
        run_with_output("test", &args(&url), fakes::backends(None).0, hooks, |l| out.push(l)).unwrap();
        let got = brain.join().unwrap();
        assert!(got.frames >= 1, "{out:?}");
        assert!(out.contains(&"consent: accepted for Anthropic".to_string()), "{out:?}");

        // The same recipients on the next run: no question.
        let (url, brain) = stub_brain(anthropic_brain());
        let (hooks, asked) = real_hooks(&path, &[]);
        run_with_output("test", &args(&url), fakes::backends(None).0, hooks, |_| {}).unwrap();
        assert!(brain.join().unwrap().frames >= 1);
        assert!(asked.borrow().is_empty());

        // A hosted safety check adds OpenAI: ask again before any frame.
        let mut more = anthropic_brain();
        more["decider"] = "openai:gpt-6-luna".into();
        let (url, brain) = stub_brain(more);
        let (hooks, asked) = real_hooks(&path, &[Some("n\n")]);
        let err = run_with_output("test", &args(&url), fakes::backends(None).0, hooks, |_| {}).unwrap_err();
        assert_eq!(err, "no screen sent: you did not accept");
        assert_eq!(brain.join().unwrap().frames, 0);
        assert!(asked.borrow()[0].contains("OpenAI is new"), "{:?}", asked.borrow());
        let _ = std::fs::remove_dir_all(path.parent().unwrap());
    }

    #[test]
    fn yes_is_a_flag() {
        assert!(parse_args(&s(&["--yes"])).unwrap().yes);
        assert!(!parse_args(&s(&[])).unwrap().yes);
    }

    #[test]
    fn a_refused_request_ends_at_once_with_the_brains_words() {
        use crate::protocol::{encode, ev};
        use crate::transport::mem_pair;
        use serde_json::json;

        let cases = [
            (
                "freefall-windows/0.2",
                "missing_key",
                "No key for OpenRouter. Run setx OPENROUTER_API_KEY <your key> in a terminal, then start Freefall again.",
            ),
            (
                "freefall-linux/0.2",
                "missing_key",
                "No key for OpenRouter. Run export OPENROUTER_API_KEY=<your key>, then start Freefall from that terminal.",
            ),
            (
                "freefall-linux/0.2",
                "dry_run_only",
                "The demo model only runs in dry run.",
            ),
        ];
        for (client, code, message) in cases {
            let (transport, mut brain) = mem_pair();
            let mut c = Client::new(ClientConfig::new(client), transport, fakes::backends(None).0);
            let created = json!({"session": "s_1", "brain": "test"});
            brain
                .send_text(encode(ev::SESSION_CREATED, Some("s_1"), 0.0, 1, &created))
                .unwrap();
            c.start(Duration::from_secs(1)).unwrap();
            let error = json!({"code": code, "message": message});
            brain.send_text(encode(ev::ERROR, Some("s_1"), 1.0, 2, &error)).unwrap();
            // The clock stands still for a few reads: without the fix the
            // loop waits out the whole budget and says "timed out".
            let budget = Duration::from_secs(30);
            let mut clock = [0, 0, 0, 0].into_iter().map(Duration::from_secs);
            let outcome = wait_for_task(&mut c, budget, false, || clock.next().unwrap_or(budget));
            assert_eq!(outcome, Err(message.to_string()), "{client} {code}");
        }
    }

    #[test]
    fn refresh_only_while_the_task_is_pending() {
        use crate::protocol::{encode, ev};
        use crate::transport::mem_pair;
        use serde_json::json;

        let check = |states: &[&str], seconds, expected, frames| {
            let (transport, mut brain) = mem_pair();
            let (backends, h) = fakes::backends(Some(FAKE_TARGET));
            let mut cfg = ClientConfig::new("test");
            cfg.scope = CaptureScope::Private {
                display: 1,
                binding: FAKE_TARGET,
                name: "Fixture".into(),
            };
            let mut c = Client::new(cfg, transport, backends);
            let created = json!({"session": "s_1", "brain": "test"});
            brain
                .send_text(encode(ev::SESSION_CREATED, Some("s_1"), 0.0, 1, &created))
                .unwrap();
            c.start(Duration::from_secs(1)).unwrap();
            c.capture_once().unwrap();
            for (i, state) in states.iter().enumerate() {
                let task = json!({"task_id": 1, "state": state, "title": "test"});
                brain
                    .send_text(encode(ev::TASK_UPDATED, Some("s_1"), 1.0, i as u64 + 2, &task))
                    .unwrap();
            }
            // The first read reaches the one-second refresh boundary.
            let budget = Duration::from_secs(seconds);
            let mut clock = [0, 1, 1, 1].into_iter().map(Duration::from_secs);
            let outcome = wait_for_task(&mut c, budget, false, || clock.next().unwrap_or(budget));
            assert_eq!(outcome, expected);
            assert_eq!(*h.grabs.borrow(), frames);
            assert_eq!(h.ax_reads.borrow().len(), frames as usize);
        };
        check(&["done"], u64::MAX, Ok(()), 1);
        check(&["stopped"], 2, Err("task stopped".into()), 1);
        check(&["active"], 1, Err(TASK_TIMEOUT.into()), 1);
        check(&["active", "done"], 2, Ok(()), 2);
    }

    fn voice_session(
        monitor: crate::session::UserMonitor,
    ) -> (Client<crate::transport::MemTransport>, crate::transport::MemTransport) {
        use crate::protocol::{encode, ev};
        use crate::transport::mem_pair;
        use serde_json::json;

        let (transport, mut brain) = mem_pair();
        let mut c = Client::new(ClientConfig::new("test"), transport, fakes::backends(None).0);
        c.set_user_monitor(monitor);
        let created = json!({"session": "s_1", "brain": "test"});
        brain
            .send_text(encode(ev::SESSION_CREATED, Some("s_1"), 0.0, 1, &created))
            .unwrap();
        c.start(Duration::from_secs(1)).unwrap();
        (c, brain)
    }

    /// Everything the client sent after session.create: ("audio", seq, bytes) or (type, 0, 0).
    fn sent(brain: &mut crate::transport::MemTransport) -> Vec<(String, u32, usize)> {
        use crate::media::{self, MediaKind};
        use crate::transport::Incoming;

        let mut out = Vec::new();
        while let Some(m) = brain.recv(Duration::from_millis(10)).unwrap() {
            match m {
                Incoming::Binary(b) => {
                    let (kind, _, seq, payload) = media::decode(&b).unwrap();
                    assert_eq!(kind, MediaKind::AudioIn);
                    out.push(("audio".into(), seq, payload.len()));
                }
                Incoming::Text(t) => {
                    let v: serde_json::Value = serde_json::from_str(&t).unwrap();
                    if v["type"] == "input.audio.end" {
                        assert_eq!(v["data"], serde_json::json!({}), "input.audio.end carries no data");
                    }
                    out.push((v["type"].as_str().unwrap().into(), 0, 0));
                }
                Incoming::Closed => break,
            }
        }
        out.retain(|(k, _, _)| k != "session.create");
        out
    }

    #[test]
    fn a_recording_goes_out_in_40_ms_chunks_then_input_audio_end() {
        let (mut c, mut brain) = voice_session(Box::new(Vec::new));
        let v = Voice::fake();
        let stopped = {
            let mic = fakes::FakeMic::tone(
                audio::MicFormat {
                    rate: 48_000,
                    channels: 2,
                },
                1.0,
                440.0,
            );
            let stopped = mic.stopped.clone();
            let rec = Recorder::start(Box::new(mic)).unwrap();
            let mut done = v.done;
            assert_eq!(
                record(&mut c, rec, &mut done).unwrap(),
                Recorded::Sent {
                    seconds: 1.0,
                    full: false
                }
            );
            stopped
        };
        assert_eq!(*stopped.borrow(), 1, "the microphone is closed once");
        let out = sent(&mut brain);
        let (end, audio) = out.split_last().unwrap();
        assert_eq!(end.0, "input.audio.end");
        // 1 s at 24 kHz is 25 chunks of 960 samples; sequence numbers count up from 1.
        assert_eq!(audio.len(), 25);
        for (i, (kind, seq, bytes)) in audio.iter().enumerate() {
            assert_eq!(
                (kind.as_str(), *seq, *bytes),
                ("audio", i as u32 + 1, audio::CHUNK_SAMPLES * 2)
            );
        }
    }

    #[test]
    fn the_user_ends_the_recording_or_esc_twice_drops_it() {
        use crate::safety::{UserEvent, UserEventKind};

        let tone = || {
            fakes::FakeMic::tone(
                audio::MicFormat {
                    rate: 24_000,
                    channels: 1,
                },
                5.0,
                440.0,
            )
        };
        // Done after three reads: what was read goes out, then input.audio.end.
        let (mut c, mut brain) = voice_session(Box::new(Vec::new));
        let mut polls = 0;
        let mut done = move || {
            polls += 1;
            polls > 3
        };
        let rec = Recorder::start(Box::new(tone())).unwrap();
        let Recorded::Sent { seconds, full } = record(&mut c, rec, &mut done).unwrap() else {
            panic!("not sent")
        };
        assert!((seconds - 0.03).abs() < 1e-9 && !full, "{seconds}");
        let out = sent(&mut brain);
        assert_eq!(out.last().unwrap().0, "input.audio.end");
        assert_eq!(out.iter().filter(|o| o.0 == "audio").count(), 1, "the tail only");

        // Esc twice on the third poll: the mic stops, nothing more is sent and
        // no input.audio.end, so the brain transcribes nothing.
        let esc = UserEvent {
            kind: UserEventKind::KeyDown { escape: true },
            tag: 0,
            t: 1.0,
        };
        let mut polls = 0;
        let monitor = Box::new(move || {
            polls += 1;
            if polls == 3 { vec![esc, esc] } else { Vec::new() }
        });
        let (mut c, mut brain) = voice_session(monitor);
        let mic = tone();
        let stopped = mic.stopped.clone();
        let rec = Recorder::start(Box::new(mic)).unwrap();
        assert_eq!(record(&mut c, rec, &mut || false).unwrap(), Recorded::Dropped);
        assert!(c.stopped());
        assert_eq!(*stopped.borrow(), 1);
        let out = sent(&mut brain);
        assert_eq!(out.iter().filter(|o| o.0 == "audio").count(), 0, "{out:?}");
        assert!(out.iter().any(|o| o.0 == "computer.input.nack"), "{out:?}");
        assert!(!out.iter().any(|o| o.0 == "input.audio.end"), "{out:?}");
        assert!(!c.send_audio(&[0, 0]).unwrap() && !c.end_audio().unwrap());
    }

    #[test]
    fn voice_needs_a_microphone_and_excludes_text() {
        let a = parse_args(&s(&["--fake", "--voice"])).unwrap();
        assert!(a.voice && a.text.is_none());
        assert!(parse_args(&s(&["--voice", "--text", "hi"])).is_err());
        let no_mic = RunHooks {
            voice: None,
            ..RunHooks::fake()
        };
        let err = run_with(
            "test",
            &Args {
                brain: "ws://127.0.0.1:9/v1/session".into(),
                fake: false,
                ..a
            },
            fakes::backends(None).0,
            no_mic,
        )
        .unwrap_err();
        assert!(err.contains("cannot record the microphone"), "{err}");
    }

    #[test]
    fn missing_values_cannot_swallow_client_flags() {
        // A newly advertised flag must not silently become the preceding option's value.
        let flags = USAGE.split([' ', '[', ']']).filter(|word| word.starts_with("--"));
        for flag in flags.chain(["--help", "-h"]) {
            for option in ["--text", "--private", "--brain", "--mode", "--seconds"] {
                assert_eq!(parse_args(&s(&[option, flag])), Err(format!("{option} needs a value")));
            }
        }
    }

    #[test]
    fn blank_option_values_are_rejected_without_trimming_valid_text() {
        for blank in ["", " \t "] {
            for option in ["--private", "--brain", "--mode", "--seconds"] {
                let args = s(&["--fake", "--text", "hi", option, blank]);
                assert_eq!(parse_args(&args), Err(format!("{option} needs a value")));
            }
            let args = s(&["--mode", "background", "--private", blank]);
            assert_eq!(parse_args(&args), Err("--private needs a value".into()));
            let args = s(&["--text", blank, "--text", "later"]);
            assert_eq!(parse_args(&args), Err("--text needs a non-empty request".into()));
        }
        let args = parse_args(&s(&["--fake", "--private", "My Editor", "--text", "  hello  "])).unwrap();
        assert_eq!(args.private.as_deref(), Some("My Editor"));
        assert_eq!(args.text.as_deref(), Some("  hello  "));
    }

    #[test]
    fn flags_inside_request_text_are_literal() {
        for text in ["-1", "--example", "explain --fake"] {
            let args = parse_args(&s(&["--text", text, "--fake"])).unwrap();
            assert!(args.fake);
            assert_eq!(args.text.as_deref(), Some(text));
        }
    }

    /// A Private-mode target that has not repainted yet: no window for the
    /// first `hidden` listings, then the fake's.
    struct Late {
        inner: fakes::FakeCapture,
        hidden: std::cell::Cell<u32>,
    }

    impl crate::backend::Capture for Late {
        fn displays(&self) -> Vec<crate::protocol::DisplayInfo> {
            self.inner.displays()
        }
        fn display_bounds(&self, display: u32) -> Option<[f64; 4]> {
            self.inner.display_bounds(display)
        }
        fn windows(&self) -> Vec<crate::privacy::WindowInfo> {
            if self.hidden.get() > 0 {
                self.hidden.set(self.hidden.get() - 1);
                return Vec::new();
            }
            self.inner.windows()
        }
        fn grab(&mut self, display: u32, plan: &crate::privacy::CapturePlan) -> Result<crate::backend::Frame, String> {
            self.inner.grab(display, plan)
        }
    }

    #[test]
    fn the_first_frame_and_its_table_go_out_before_the_task() {
        use crate::privacy::AxNode;
        use crate::transport::mem_pair;

        let late = |hidden| {
            let (mut backends, h) = fakes::backends(Some(FAKE_TARGET));
            let mut inner = fakes::FakeCapture::new();
            inner.owner = Some(FAKE_TARGET);
            inner.windows = backends.capture.windows();
            backends.capture = Box::new(Late {
                inner,
                hidden: std::cell::Cell::new(hidden),
            });
            h.tree.borrow_mut().push(AxNode {
                role: "button".into(),
                title: Some("Press me".into()),
                owner: Some(FAKE_TARGET),
                rect: [10, 10, 80, 30],
                ..AxNode::default()
            });
            let (transport, brain) = mem_pair();
            let mut cfg = ClientConfig::new("test");
            cfg.scope = CaptureScope::Private {
                display: 1,
                binding: FAKE_TARGET,
                name: "Fixture".into(),
            };
            (Client::new(cfg, transport, backends), brain)
        };

        let (mut c, mut brain) = late(2);
        assert_eq!(first_frame(&mut c, Duration::from_secs(3), Instant::now()), Ok(true));
        let mut kinds = Vec::new();
        while let Ok(Some(msg)) = brain.recv(Duration::ZERO) {
            if let crate::transport::Incoming::Text(t) = msg {
                let v: serde_json::Value = serde_json::from_str(&t).unwrap();
                kinds.push(v["type"].as_str().unwrap().to_string());
            }
        }
        assert_eq!(kinds, ["media.frame.meta", "ax.elements"]);

        let (mut c, _brain) = late(u32::MAX);
        let start = Instant::now();
        assert_eq!(first_frame(&mut c, Duration::from_millis(300), start), Ok(false));
        assert!(start.elapsed() < Duration::from_secs(2), "gives up after the budget");
    }

    #[test]
    fn dry_run_is_the_default_and_drive_is_refused() {
        let a = parse_args(&s(&["--fake", "--text", "hi"])).unwrap();
        assert_eq!(
            (a.mode, a.fake, a.brain.as_str()),
            (Mode::DryRun, true, DEFAULT_BRAIN_URL)
        );
        assert!(parse_args(&s(&["--text", "  "])).is_err());
        assert!(parse_args(&s(&["--mode", "drive"])).is_err());
        assert!(
            parse_args(&s(&["--mode", "background"]))
                .unwrap_err()
                .contains("--private"),
            "full screen binds no app, so background could never act"
        );
        for mode in ["dry-run", "guide"] {
            assert!(parse_args(&s(&["--mode", mode])).is_ok(), "{mode} needs no --private");
        }
        assert!(parse_args(&s(&["--mode"])).is_err());
        assert!(parse_args(&s(&["--bogus"])).is_err());
        assert_eq!(
            parse_args(&s(&["--mode", "background", "--private", "FixtureApp"]))
                .unwrap()
                .private
                .as_deref(),
            Some("FixtureApp")
        );
    }
}
