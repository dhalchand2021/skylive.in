//! The command line both client binaries share.
//!
//! ```text
//! freefall-windows --fake [--brain ws://127.0.0.1:8765/v1/session] [--text "..."]
//!                  [--mode dry-run|background|drive] [--private NAME] [--seconds N]
//! ```
//!
//! Dry-run is the default. `--fake` uses the fake backends (fixture frame,
//! scripted accessibility tree, input recorder): nothing on this machine is
//! captured or touched. Without `--fake` the OS backends are used once they
//! exist. A headless client denies every confirmation.

use std::time::{Duration, Instant};

use crate::backend::Backends;
use crate::disclosure;
use crate::fakes;
use crate::privacy::{CaptureScope, TargetBinding, private_display};
use crate::protocol::{BrainEvent, DEFAULT_BRAIN_URL, Mode};
use crate::safety::MONITOR_LOST;
use crate::session::{Client, ClientConfig, UserMonitor};
use crate::transport::{Transport, WsTransport};

#[derive(Debug, Clone, PartialEq)]
pub struct Args {
    pub brain: String,
    pub text: Option<String>,
    pub mode: Mode,
    pub private: Option<String>,
    pub fake: bool,
    pub seconds: u64,
}

/// Options that require a following value argument (#1264).
pub fn takes_value(flag: &str) -> bool {
    matches!(
        flag,
        "--brain" | "--text" | "--mode" | "--private" | "--display" | "--seconds"
    )
}

fn is_client_flag(flag: &str) -> bool {
    takes_value(flag) || matches!(flag, "--fake" | "--help" | "-h")
}

pub fn parse_args(args: &[String]) -> Result<Args, String> {
    let (args, display) = parse_args_with_display(args)?;
    if display.is_some() {
        return Err("--display requires the Windows client".into());
    }
    Ok(args)
}

/// Clients that can restrict full-screen capture to one monitor opt in here (#1308).
/// Keep the selection separate from the shared session arguments.
pub fn parse_args_with_display(args: &[String]) -> Result<(Args, Option<u32>), String> {
    let mut display = None;
    let mut a = Args {
        brain: DEFAULT_BRAIN_URL.into(),
        text: None,
        mode: Mode::DryRun,
        private: None,
        fake: false,
        seconds: 30,
    };
    let mut it = args.iter();
    while let Some(flag) = it.next() {
        // A missing value must never consume `--fake` (or another client flag)
        // and silently select real desktop backends (#1264).
        let mut value = || match it.next() {
            Some(v) if flag == "--text" && v.trim().is_empty() => Err("--text needs a non-empty request".into()),
            Some(v) if !v.trim().is_empty() && !is_client_flag(v) => Ok(v.clone()),
            _ => Err(format!("{flag} needs a value")),
        };
        match flag.as_str() {
            "--brain" => a.brain = value()?,
            "--text" => a.text = Some(value()?),
            "--mode" => a.mode = Mode::parse(&value()?).ok_or("mode is dry-run, background, guide or drive")?,
            "--private" => a.private = Some(value()?),
            "--display" => {
                if display.is_some() {
                    return Err("choose only one --display".into());
                }
                let number = value()?.parse::<u32>().ok().filter(|&n| n > 0);
                display = Some(number.ok_or("--display needs a positive display number")?);
            }
            "--seconds" => a.seconds = value()?.parse().map_err(|_| "seconds must be a number")?,
            "--fake" => a.fake = true,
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
    if display.is_some() && a.private.is_some() {
        return Err("choose either --private or --display".into());
    }
    if display.is_some() && a.mode == Mode::Background {
        return Err("background mode requires --private, not --display".into());
    }
    Ok((a, display))
}

pub const USAGE: &str =
    "usage: --fake [--brain URL] [--text TEXT] [--mode dry-run|background|guide] [--private NAME] [--seconds N]";

/// The fake app instance `--private` binds to in fake runs.
pub const FAKE_TARGET: TargetBinding = TargetBinding {
    pid: 4242,
    start_time: 1,
};
const TASK_TIMEOUT: &str = "timed out before the task ended";

/// The binaries' exit code for a run: 0 when the task finished (or there was
/// no task, only a connection check), 1 with the reason on stderr otherwise.
/// Lines already went to stdout, so a failed task still shows its results.
pub fn exit_code(result: Result<(), String>) -> i32 {
    match result {
        Ok(()) => 0,
        Err(e) => {
            eprintln!("error: {e}");
            1
        }
    }
}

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
    exit_code(run_with_output(client_name, &a, backends, RunHooks::fake(), |line| {
        println!("{line}")
    }))
}

/// What an OS binary adds to [`run`]: the real Private-mode target and the
/// user-input monitor (low-level hooks on Windows).
pub struct RunHooks {
    /// The app instance `--private NAME` binds to.
    pub target: TargetBinding,
    /// User input from the OS monitor. The session owns it and polls it
    /// between brain messages and before every command (Esc twice stops
    /// everything, other input takes over).
    pub user_events: UserMonitor,
    /// Owner token when this run (or its launcher) started the brain.
    pub owner_token: Option<String>,
}

impl RunHooks {
    /// The hooks of a `--fake` run: the fake target and no user input.
    pub fn fake() -> Self {
        RunHooks {
            target: FAKE_TARGET,
            user_events: Box::new(Vec::new),
            owner_token: None,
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
    hooks: RunHooks,
    mut output: impl FnMut(String),
) -> Result<(), String> {
    // Don't submit a task the client would abandon at once.
    if a.text.is_some() && a.seconds == 0 {
        return Err(TASK_TIMEOUT.into());
    }
    let mut cfg = ClientConfig::new(client_name);
    cfg.mode = a.mode;
    cfg.owner_token = hooks.owner_token;
    if let Some(name) = &a.private {
        // Select once. Capture still checks the bound instance on every frame.
        let display = if cfg.platform.as_deref() == Some("windows") {
            match backends.capture.displays().as_slice() {
                [] => return Err("no display".into()),
                [only] => only.id,
                displays => private_display(hooks.target, displays, &backends.capture.windows())
                    .ok_or_else(|| format!("no visible window of {name:?} on any display"))?,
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
    let t = WsTransport::connect(&a.brain, Duration::from_secs(5))?;
    let mut c = Client::new(cfg, t, backends);
    c.set_user_monitor(hooks.user_events);
    let created = c.start(Duration::from_secs(5))?;
    output(format!("session {} with {}", created.session, created.brain));
    output(disclosure::line(&created, &disclosure::env_base_url));
    c.capture_once()?;
    let outcome = match &a.text {
        None => Ok(()), // a connection check
        Some(text) => {
            c.send_text(text)?;
            let start = Instant::now();
            wait_for_task(&mut c, Duration::from_secs(a.seconds), || start.elapsed())
        }
    };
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
    if let Some(line) = stopped_line(&c) {
        output(line);
    }
    if !released.is_empty() {
        output(format!("released: {}", released.join(", ")));
    }
    outcome.and_then(|()| lost_monitor(&c))
}

/// The exit line for a run that Esc twice or a lost input monitor stopped.
fn stopped_line<T: Transport>(c: &Client<T>) -> Option<String> {
    c.stopped()
        .then(|| format!("stopped: {}", c.stop_reason().unwrap_or("Esc pressed twice")))
}

/// A run that a lost input monitor stopped failed: exit 1, with the reason
/// on stderr. The user's own Esc twice did not.
fn lost_monitor<T: Transport>(c: &Client<T>) -> Result<(), String> {
    match c.stop_reason() {
        Some(reason) if c.stopped() && reason == MONITOR_LOST => Err(reason.into()),
        _ => Ok(()),
    }
}

/// Answer the brain until the task ends. `Ok` when it is done or the user
/// pressed Esc twice (their own stop, reported as a line); an error when the
/// brain stopped it or `budget` ran out. Polls take the remaining budget, so a
/// huge `--seconds` never overflows an `Instant`.
fn wait_for_task<T: Transport>(
    c: &mut Client<T>,
    budget: Duration,
    mut elapsed: impl FnMut() -> Duration,
) -> Result<(), String> {
    // Allow one repaint at the 4 fps cadence of the Swift and Python clients (#549).
    const REPAINT: Duration = Duration::from_millis(250);
    const PERIOD: Duration = Duration::from_secs(1);
    let mut response: Option<Duration> = None;
    let mut regular = PERIOD;
    let mut last_frame = Duration::ZERO;
    let mut last_error: Option<String> = None;
    loop {
        let now = elapsed();
        let remaining = budget.saturating_sub(now);
        if remaining.is_zero() {
            break;
        }
        c.poll_user()?;
        if c.stopped() {
            return Ok(());
        }
        // Coalesce a burst after its latest action. Let the regular check wait
        // at most one repaint, and never capture two frames back to back.
        let due = |response: Option<Duration>| {
            response
                .unwrap_or(regular)
                .min(regular.saturating_add(REPAINT))
                .max(last_frame.saturating_add(REPAINT))
        };
        let timeout = remaining.min(due(response).saturating_sub(now));
        let event = c.pump(timeout.min(Duration::from_millis(100)))?;
        if c.stopped() {
            return Ok(()); // Esc twice while a batch ran
        }
        match event {
            Some(BrainEvent::TaskUpdated(t)) => match t.state.as_str() {
                "done" => return Ok(()),
                "stopped" => return Err(last_error.unwrap_or_else(|| "task stopped".into())),
                _ => {}
            },
            // Keep the brain's error text so a subsequent task.updated("stopped")
            // reports why the task failed instead of a bare "task stopped" (#1654 / #1932).
            Some(BrainEvent::Error(e)) if !e.message.trim().is_empty() => last_error = Some(e.message),
            _ => {}
        }
        // A read can cross both the refresh interval and the task timeout.
        let now = elapsed();
        if now >= budget {
            break;
        }
        let actions = c.take_background_actions();
        if actions != 0 {
            // In a burst the first visible change can belong to the preceding
            // command. Give the last one a second frame interval to show up.
            let delay = if actions > 1 || response.is_some() {
                REPAINT * 2
            } else {
                REPAINT
            };
            response = Some(now.saturating_add(delay));
        }
        if now >= due(response) {
            c.poll_user()?;
            if c.stopped() {
                return Ok(());
            }
            c.capture_once()?;
            // A regular capture may have preceded the last action's repaint.
            response = response.filter(|at| *at > now);
            last_frame = elapsed();
            if now >= regular {
                regular = last_frame.saturating_add(PERIOD);
            }
        }
    }
    Err(TASK_TIMEOUT.into())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::safety::{UserEvent, UserEventKind};

    fn s(v: &[&str]) -> Vec<String> {
        v.iter().map(|x| x.to_string()).collect()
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
            let outcome = wait_for_task(&mut c, budget, || clock.next().unwrap_or(budget));
            assert_eq!(outcome, expected);
            assert_eq!(*h.grabs.borrow(), frames);
            assert_eq!(h.ax_reads.borrow().len(), frames as usize);
        };
        check(&["done"], u64::MAX, Ok(()), 1);
        check(&["stopped"], 2, Err("task stopped".into()), 1);
        check(&["active"], 1, Err(TASK_TIMEOUT.into()), 1);
        check(&["active", "done"], 2, Ok(()), 2);
    }

    #[test]
    fn stopped_task_reports_the_brains_preceding_error_message() {
        use crate::protocol::{encode, ev};
        use crate::transport::mem_pair;
        use serde_json::json;

        let (transport, mut brain) = mem_pair();
        let (backends, _h) = fakes::backends(Some(FAKE_TARGET));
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

        let msg = "Model call failed (openrouter:google/gemini-3.1-flash-lite): no OpenRouter API key";
        let err = json!({"code": "error", "message": msg});
        let stopped = json!({"task_id": 1, "state": "stopped", "title": "test"});
        brain.send_text(encode(ev::ERROR, Some("s_1"), 1.0, 2, &err)).unwrap();
        brain
            .send_text(encode(ev::TASK_UPDATED, Some("s_1"), 1.1, 3, &stopped))
            .unwrap();

        let outcome = wait_for_task(&mut c, Duration::from_secs(5), || Duration::ZERO);
        assert_eq!(outcome, Err(msg.into()));
    }

    fn frame_times(mode: Mode, batches: &[(u64, &[&str])], done: u64) -> Vec<u128> {
        frame_times_with(mode, batches, done, &[])
    }

    fn frame_times_with(mode: Mode, batches: &[(u64, &[&str])], done: u64, user: &[(u64, UserEventKind)]) -> Vec<u128> {
        use crate::privacy::AxNode;
        use crate::protocol::{encode, ev};
        use crate::transport::Incoming;
        use serde_json::json;
        use std::cell::Cell;
        use std::collections::VecDeque;
        use std::rc::Rc;

        struct Script<'a> {
            now: Rc<Cell<Duration>>,
            events: VecDeque<(Duration, String)>,
            frames: &'a mut Vec<u128>,
        }
        impl Transport for Script<'_> {
            fn send_text(&mut self, _: String) -> Result<(), String> {
                Ok(())
            }
            fn send_binary(&mut self, _: Vec<u8>) -> Result<(), String> {
                self.frames.push(self.now.get().as_millis());
                Ok(())
            }
            fn recv(&mut self, timeout: Duration) -> Result<Option<Incoming>, String> {
                let until = self.now.get() + timeout;
                if self.events.front().is_some_and(|(at, _)| *at <= until) {
                    let (at, event) = self.events.pop_front().unwrap();
                    self.now.set(at);
                    return Ok(Some(Incoming::Text(event)));
                }
                self.now.set(until);
                Ok(None)
            }
        }

        let now = Rc::new(Cell::new(Duration::ZERO));
        let mut frames = Vec::new();
        let mut events = VecDeque::new();
        let mut queue = |ms, kind, data| {
            let event = encode(kind, Some("s_1"), 0.0, events.len() as u64 + 1, &data);
            events.push_back((Duration::from_millis(ms), event));
        };
        queue(0, ev::SESSION_CREATED, json!({"session":"s_1","brain":"test"}));
        for (ms, lines) in batches {
            let cmds: Vec<_> = lines
                .iter()
                .enumerate()
                .map(|(i, line)| {
                    let mut cmd = json!({"cmd_id":format!("c_{ms}_{i}"), "line":line, "frame_seq":1});
                    if *line == "press #1" {
                        cmd["element"] = json!({"table":"t1", "n":1});
                    }
                    cmd
                })
                .collect();
            queue(*ms, ev::COMMANDS, json!({"cmds":cmds}));
        }
        queue(
            done,
            ev::TASK_UPDATED,
            json!({"task_id":1, "state":"done", "title":"test"}),
        );
        let (backends, h) = fakes::backends(Some(FAKE_TARGET));
        h.tree.borrow_mut().push(AxNode {
            role: "button".into(),
            title: Some("Test".into()),
            owner: Some(FAKE_TARGET),
            rect: [30, 30, 100, 50],
            enabled: true,
            ..Default::default()
        });
        let mut cfg = ClientConfig::new("test");
        cfg.mode = mode;
        cfg.scope = CaptureScope::Private {
            display: 1,
            binding: FAKE_TARGET,
            name: "Fixture".into(),
        };
        let t = Script {
            now: now.clone(),
            events,
            frames: &mut frames,
        };
        let mut c = Client::new(cfg, t, backends);
        let (clock, mut inputs) = (now.clone(), user.to_vec());
        c.set_user_monitor(Box::new(move || {
            let reached = inputs
                .iter()
                .take_while(|(ms, _)| clock.get() >= Duration::from_millis(*ms))
                .count();
            let event = |(ms, kind): (u64, UserEventKind)| UserEvent {
                kind,
                tag: 0,
                t: ms as f64 / 1000.0,
            };
            inputs.drain(..reached).map(event).collect()
        }));
        c.start(Duration::from_secs(1)).unwrap();
        c.capture_once().unwrap();
        wait_for_task(&mut c, Duration::from_secs(2), || now.get()).unwrap();
        drop(c);
        frames
    }

    #[test]
    fn background_refresh_follows_the_last_action_and_keeps_the_regular_check() {
        let run = |batches: &[(u64, &[&str])]| frame_times(Mode::Background, batches, 1150);
        assert_eq!(run(&[(50, &["click 44 44", "done", "invalid"])]), [0, 300, 1000]);
        assert_eq!(run(&[(50, &["press #1"])]), [0, 300, 1000]);
        assert_eq!(run(&[(0, &["press tab"]), (50, &["press #1"])]), [0, 550, 1000]);
        assert_eq!(run(&[(50, &["press #1", "press tab"])]), [0, 550, 1000]);
        assert_eq!(run(&[(850, &["press tab"])]), [0, 1100]);
        let burst: &[(u64, &[&str])] = &[(990, &["press x"]), (1190, &["press y"]), (1249, &["press z"])];
        assert_eq!(frame_times(Mode::Background, burst, 1800), [0, 1250, 1749]);
    }

    #[test]
    fn esc_twice_before_the_early_frame_stops_without_capturing_it() {
        let click: &[(u64, &[&str])] = &[(50, &["click 44 44"])];
        let esc = UserEventKind::KeyDown { escape: true };
        assert_eq!(
            frame_times_with(Mode::Background, click, 1150, &[(260, esc), (270, esc)]),
            [0]
        );
        let own = [(260, UserEventKind::MouseDown), (270, UserEventKind::MouseUp)];
        assert_eq!(frame_times_with(Mode::Background, click, 1150, &own), [0, 300, 1000]);
        assert_eq!(frame_times(Mode::Background, click, 1150), [0, 300, 1000]);
    }

    #[test]
    fn an_action_after_a_late_regular_check_still_waits_one_repaint() {
        let pair: &[(u64, &[&str])] = &[(800, &["press x"]), (900, &["press y"])];
        let frames = frame_times(Mode::Background, pair, 1600);
        assert_eq!(frames, [0, 1250, 1500]);
        assert!(frames.windows(2).all(|w| w[1] - w[0] >= 250), "{frames:?}");
    }

    #[test]
    fn no_extra_frame_for_finished_refused_or_simulated_actions() {
        let click = &[(0, &["click 44 44"][..])];
        assert_eq!(frame_times(Mode::Background, click, 250), [0]);
        for mode in [Mode::DryRun, Mode::Guide] {
            assert_eq!(frame_times(mode, click, 1100), [0, 1000]);
        }
        let lines = &[
            "invalid",
            "click -1 -1",
            "move 5 5",
            "scroll 5 5 0 0",
            "release all",
            "wait 5",
            "done",
        ];
        assert_eq!(frame_times(Mode::Background, &[(0, lines)], 1100), [0, 1000]);
    }

    #[test]
    fn the_stopped_line_names_why_the_run_stopped() {
        use crate::safety::{MONITOR_LOST_TAG, UserEvent, UserEventKind};
        use crate::transport::mem_pair;

        let esc = |tag, t| UserEvent {
            kind: UserEventKind::KeyDown { escape: true },
            tag,
            t,
        };
        // The exit line and the run's result.
        let end = |events: &[UserEvent]| {
            let (transport, _brain) = mem_pair();
            let (backends, _) = fakes::backends(None);
            let mut c = Client::new(ClientConfig::new("test"), transport, backends);
            assert_eq!((stopped_line(&c), lost_monitor(&c)), (None, Ok(())));
            for e in events {
                c.on_user_event(*e).unwrap();
            }
            (stopped_line(&c), lost_monitor(&c))
        };
        let lost = [esc(MONITOR_LOST_TAG, 5.0), esc(MONITOR_LOST_TAG, 5.01)];
        assert_eq!(
            end(&lost),
            (Some(format!("stopped: {MONITOR_LOST}")), Err(MONITOR_LOST.to_string()))
        );
        assert_eq!(
            MONITOR_LOST,
            "the input monitor stopped, so Esc twice could no longer be heard"
        );
        // The user's own stop is not a failure.
        let real = [esc(0, 1.0), esc(0, 1.2)];
        assert_eq!(end(&real), (Some("stopped: Esc pressed twice".into()), Ok(())));
        // A loss after a real Esc twice keeps the first reason.
        assert_eq!(
            end(&[real[0], real[1], lost[0], lost[1]]),
            (Some("stopped: Esc pressed twice".into()), Ok(()))
        );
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

    #[test]
    fn display_selection_is_opt_in_and_exclusive() {
        let args = s(&["--text", "check the graph", "--display", "2"]);
        let (a, display) = parse_args_with_display(&args).unwrap();
        assert_eq!(display, Some(2));
        assert_eq!(a.mode, Mode::DryRun);
        assert!(a.private.is_none());
        assert!(
            parse_args(&args).is_err(),
            "other clients must not ignore the selection"
        );
        assert_eq!(parse_args_with_display(&[]).unwrap().1, None);
        for args in [
            s(&["--display", "0"]),
            s(&["--display", "-1"]),
            s(&["--display", "4294967296"]),
            s(&["--display"]),
            s(&["--text", "--display"]),
            s(&["--display", "1", "--display", "2"]),
            s(&["--display", "1", "--mode", "background"]),
            s(&["--display", "1", "--private", "Editor"]),
            s(&["--private", "Editor", "--display", "1"]),
        ] {
            assert!(parse_args_with_display(&args).is_err(), "{args:?}");
        }
    }

    #[test]
    fn missing_values_cannot_swallow_client_flags() {
        let flags = USAGE
            .split([' ', '[', ']'])
            .filter(|word| word.starts_with("--"))
            .chain(["--display", "--help", "-h"]);
        for flag in flags {
            for option in ["--text", "--private", "--brain", "--mode", "--display", "--seconds"] {
                assert_eq!(
                    parse_args_with_display(&s(&[option, flag])),
                    Err(format!("{option} needs a value")),
                    "option={option} flag={flag}"
                );
            }
        }
        assert_eq!(
            parse_args_with_display(&s(&["--text", "--fake", "--display", "1"])),
            Err("--text needs a value".into())
        );
    }

    #[test]
    fn blank_option_values_are_rejected_without_trimming_valid_text() {
        for blank in ["", " \t "] {
            for option in ["--private", "--brain", "--mode", "--display", "--seconds"] {
                let args = s(&["--fake", "--text", "hi", option, blank]);
                assert_eq!(
                    parse_args_with_display(&args),
                    Err(format!("{option} needs a value")),
                    "option={option} blank={blank:?}"
                );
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
}
