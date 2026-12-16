//! The command line both client binaries share.
//!
//! ```text
//! freefall-windows --fake [--brain ws://127.0.0.1:8765/v1/session] [--text "..."]
//!                  [--mode dry-run|background|guide|drive] [--yes-drive]
//!                  [--private NAME] [--display N] [--seconds N]
//! ```
//!
//! Dry-run is the default. `--fake` uses the fake backends (fixture frame,
//! scripted accessibility tree, input recorder): nothing on this machine is
//! captured or touched. Without `--fake`, Windows uses real OS backends.
//! Drive requires --yes-drive and working native user-input hooks. A headless
//! client denies every confirmation, including in an opted-in Drive session.

use std::time::{Duration, Instant};

use crate::backend::Backends;
use crate::fakes;
use crate::privacy::{CaptureScope, TargetBinding};
use crate::protocol::{BrainEvent, DEFAULT_BRAIN_URL, Mode};
use crate::session::{Client, ClientConfig};
use crate::transport::WsTransport;

#[derive(Debug, Clone, PartialEq)]
pub struct Args {
    pub brain: String,
    pub text: Option<String>,
    pub mode: Mode,
    pub yes_drive: bool,
    pub private: Option<String>,
    pub display: u32,
    pub fake: bool,
    pub seconds: u64,
}

pub fn parse_args(args: &[String]) -> Result<Args, String> {
    let mut a = Args {
        brain: DEFAULT_BRAIN_URL.into(),
        text: None,
        mode: Mode::DryRun,
        yes_drive: false,
        private: None,
        display: 1,
        fake: false,
        seconds: 30,
    };
    let mut it = args.iter();
    while let Some(flag) = it.next() {
        let mut value = || it.next().cloned().ok_or(format!("{flag} needs a value"));
        match flag.as_str() {
            "--brain" => a.brain = value()?,
            "--text" => a.text = Some(value()?),
            "--mode" => a.mode = Mode::parse(&value()?).ok_or("mode is dry-run, background, guide or drive")?,
            "--yes-drive" => a.yes_drive = true,
            "--private" => a.private = Some(value()?),
            "--display" => a.display = value()?.parse().map_err(|_| "display must be a positive number")?,
            "--seconds" => a.seconds = value()?.parse().map_err(|_| "seconds must be a number")?,
            "--fake" => a.fake = true,
            "--help" | "-h" => return Err(USAGE.into()),
            other => return Err(format!("unknown argument {other}\n{USAGE}")),
        }
    }
    if a.mode == Mode::Drive && !a.yes_drive {
        return Err("drive mode needs explicit --yes-drive consent (real mouse and keyboard; Esc twice stops)".into());
    }
    if a.yes_drive && a.mode != Mode::Drive {
        return Err("--yes-drive requires --mode drive".into());
    }
    if a.display == 0 {
        return Err("display must be a positive number".into());
    }
    Ok(a)
}

pub const USAGE: &str = "usage: [--fake] [--brain URL] [--text TEXT] [--mode dry-run|background|guide|drive] [--yes-drive] [--private NAME] [--display N] [--seconds N]";

/// The fake app instance `--private` binds to in fake runs.
pub const FAKE_TARGET: TargetBinding = TargetBinding { pid: 4242, start_time: 1 };

pub fn main(client_name: &str, real: fn() -> Result<Backends, String>) -> i32 {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.len() == 1 && matches!(args[0].as_str(), "--help" | "-h") {
        println!("{USAGE}");
        return 0;
    }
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
    match run(client_name, &a, backends) {
        Ok(lines) => {
            for l in lines {
                println!("{l}");
            }
            0
        }
        Err(e) => {
            eprintln!("error: {e}");
            1
        }
    }
}

/// Connect, send one request, answer the brain until the task ends or time is up.
pub fn run(client_name: &str, a: &Args, backends: Backends) -> Result<Vec<String>, String> {
    let mut cfg = ClientConfig::new(client_name);
    cfg.mode = a.mode;
    cfg.drive_consent = a.mode == Mode::Drive && a.yes_drive;
    if a.mode == Mode::Drive && !cfg.drive_consent {
        return Err("drive mode needs explicit --yes-drive consent".into());
    }
    if a.mode == Mode::Drive && !a.fake && !backends.input.monitoring() {
        return Err("drive mode needs a running native user-input monitor".into());
    }
    cfg.scope = CaptureScope::FullScreen { display: a.display };
    if let Some(name) = &a.private {
        let (binding, target_name) = if a.fake {
            (FAKE_TARGET, name.clone())
        } else {
            backends
                .capture
                .resolve_target(name)
                .ok_or_else(|| format!("no on-screen window of {name:?}"))?
        };
        cfg.scope = CaptureScope::Private { display: a.display, binding, name: target_name };
    }
    let t = WsTransport::connect(&a.brain, Duration::from_secs(5))?;
    let mut c = Client::new(cfg, t, backends);
    let created = c.start(Duration::from_secs(5))?;
    let mut out = vec![format!("session {} with {}", created.session, created.brain)];
    c.capture_once()?;
    if let Some(text) = &a.text {
        c.send_text(text)?;
    }
    let deadline = Instant::now() + Duration::from_secs(a.seconds);
    let mut last_frame = Instant::now();
    let mut ended = a.text.is_none();
    while Instant::now() < deadline && !ended && !c.stopped() {
        if let Some(BrainEvent::TaskUpdated(t)) = c.pump(Duration::from_millis(25))? {
            if matches!(t.state.as_str(), "done" | "stopped") {
                ended = true;
            }
        }
        if last_frame.elapsed() >= Duration::from_secs(1) {
            c.capture_once()?;
            last_frame = Instant::now();
        }
    }
    for r in &c.results {
        out.push(format!("{} ok={} {}", r.cmd_id, r.ok, r.error.clone().unwrap_or_default()));
    }
    out.extend(c.said.iter().map(|s| format!("say: {s}")));
    for mark in &c.guide {
        out.push(format!("guide: {}", serde_json::to_string(mark).map_err(|e| e.to_string())?));
    }
    c.shutdown()?;
    if c.stopped() {
        out.push("stopped by the user".into());
        ended = true;
    }
    if !ended {
        out.push("timed out before the task ended".into());
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn s(v: &[&str]) -> Vec<String> {
        v.iter().map(|x| x.to_string()).collect()
    }

    #[test]
    fn dry_run_is_the_default_and_drive_requires_explicit_consent() {
        let a = parse_args(&s(&["--fake", "--text", "hi"])).unwrap();
        assert_eq!((a.mode, a.fake, a.brain.as_str()), (Mode::DryRun, true, DEFAULT_BRAIN_URL));
        assert_eq!(a.display, 1);
        assert!(parse_args(&s(&["--mode", "drive"])).is_err());
        assert!(parse_args(&s(&["--yes-drive"])).is_err());
        assert!(parse_args(&s(&["--mode", "drive", "--yes-drive"])).unwrap().yes_drive);
        assert_eq!(parse_args(&s(&["--mode", "guide"])).unwrap().mode, Mode::Guide);
        assert_eq!(parse_args(&s(&["--display", "2"])).unwrap().display, 2);
        assert!(parse_args(&s(&["--display", "0"])).is_err());
        assert!(parse_args(&s(&["--mode"])).is_err());
        assert!(parse_args(&s(&["--bogus"])).is_err());
        assert_eq!(parse_args(&s(&["--mode", "background", "--private", "FixtureApp"])).unwrap().private.as_deref(), Some("FixtureApp"));
    }
}
