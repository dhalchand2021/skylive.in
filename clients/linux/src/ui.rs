//! `freefall-linux ui` and `freefall-linux apps`: what the desktop app
//! (`clients/linux/app`) runs. The bridge itself is `freefall_client_core::ui`;
//! this file gives it the Linux backends.

use std::io::Write;
use std::rc::Rc;

use freefall_client_core::consent::{self, Gate};
use freefall_client_core::fakes;
use freefall_client_core::runner::{self, Args, FAKE_TARGET};
use freefall_client_core::ui::{self, Config, Emit, Opened};
use serde_json::json;

use crate::display::{self, DisplayServer};
use crate::target::Candidate;
use crate::{CLIENT_NAME, real_backends, require_monitor, user_monitor, with_cause};

/// Take `--app-name NAME` out of the arguments: what the brain calls the app
/// `--private pid:N` binds.
fn take_app_name(args: Vec<String>) -> Result<(Vec<String>, Option<String>), String> {
    let mut rest = Vec::with_capacity(args.len());
    let mut name = None;
    let mut it = args.into_iter();
    while let Some(arg) = it.next() {
        if arg == "--app-name" {
            name = Some(it.next().ok_or("--app-name needs a value")?);
        } else {
            rest.push(arg);
        }
    }
    Ok((rest, name))
}

fn parse(args: Vec<String>) -> Result<(Args, Config), String> {
    let (rest, app_name) = take_app_name(args)?;
    let a = runner::parse_args(&rest)?;
    if a.text.is_some() {
        return Err("ui takes requests on stdin, not --text".into());
    }
    let cfg = Config {
        client_name: CLIENT_NAME.into(),
        brain: a.brain.clone(),
        mode: a.mode,
        app_name: app_name.or_else(|| a.private.clone()),
    };
    Ok((a, cfg))
}

fn open(a: &Args) -> Result<Opened, String> {
    if a.fake {
        let target = a.private.as_ref().map(|_| FAKE_TARGET);
        return Ok(Opened {
            backends: fakes::backends(target).0,
            target,
            user_events: Box::new(Vec::new),
            on_desktop: true,
        });
    }
    let real = real_backends(a.mode, a.private.as_deref())?;
    let monitor = require_monitor(a.mode, real.monitor).map_err(|why| with_cause(why, real.monitor_error))?;
    let wayland = display::detect(&|k| std::env::var(k).ok()) == DisplayServer::Wayland;
    Ok(Opened {
        backends: real.backends,
        target: real.target,
        user_events: user_monitor(monitor),
        on_desktop: !(wayland && a.private.is_some()),
    })
}

/// `freefall-linux ui`: exit 0 when the app quits, 1 when the session is lost.
pub fn main(args: Vec<String>) -> i32 {
    let (a, cfg) = match parse(args) {
        Ok(parsed) => parsed,
        Err(e) => {
            eprintln!("{e}");
            return 2;
        }
    };
    let emit: Emit = Rc::new(|event| {
        let mut out = std::io::stdout().lock();
        // A closed pipe is the app's end; its stdin closes too and ends this run.
        let _ = writeln!(out, "{event}").and_then(|()| out.flush());
    });
    // The app asks, so no one is asked here.
    let gate = (!a.fake).then(|| Gate::new(consent::default_path(), false, Box::new(|_| None)));
    let requests = ui::read_requests(std::io::BufReader::new(std::io::stdin()));
    let result = ui::run(&cfg, gate, &mut || open(&a), &requests, emit.clone());
    if let Err(e) = &result {
        emit(json!({"event": "closed", "message": e}));
    }
    runner::exit_code(result)
}

/// Freefall itself is never a target: it would read and press its own buttons.
fn is_ours(c: &Candidate) -> bool {
    c.names.iter().any(|n| n.to_ascii_lowercase().contains("freefall"))
}

/// The apps Private mode can bind, by the name people know (the AT-SPI or
/// window class name comes last in `names`), one entry per instance.
pub fn app_list(candidates: Vec<Candidate>) -> Vec<(String, u32)> {
    let mut apps: Vec<(String, u32)> = candidates
        .iter()
        .filter(|c| !is_ours(c))
        .filter_map(|c| Some((c.names.iter().rfind(|n| !n.trim().is_empty())?.clone(), c.binding.pid)))
        .collect();
    apps.sort_by_key(|(name, pid)| (name.to_lowercase(), *pid));
    apps
}

/// `freefall-linux apps`: the list as one JSON array.
pub fn apps_main() -> i32 {
    match crate::candidates() {
        Ok(found) => {
            let apps: Vec<_> = app_list(found)
                .into_iter()
                .map(|(name, pid)| json!({"name": name, "pid": pid}))
                .collect();
            println!("{}", json!(apps));
            0
        }
        Err(e) => {
            eprintln!("{e}");
            1
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use freefall_client_core::privacy::TargetBinding;
    use freefall_client_core::protocol::Mode;

    fn s(v: &[&str]) -> Vec<String> {
        v.iter().map(|x| x.to_string()).collect()
    }

    #[test]
    fn the_brain_hears_the_apps_name_not_its_pid() {
        let (a, cfg) = parse(s(&[
            "--mode",
            "background",
            "--private",
            "pid:7",
            "--app-name",
            "Text Editor",
        ]))
        .unwrap();
        assert_eq!(a.private.as_deref(), Some("pid:7"));
        assert_eq!(
            (cfg.app_name.as_deref(), cfg.mode),
            (Some("Text Editor"), Mode::Background)
        );
    }

    #[test]
    fn the_shared_rules_hold_for_the_app_too() {
        assert!(parse(s(&["--mode", "drive"])).is_err(), "no Drive on these clients yet");
        assert!(
            parse(s(&["--mode", "background"])).is_err(),
            "background needs a target"
        );
        assert!(parse(s(&["--text", "hi"])).is_err());
        assert!(parse(s(&["--app-name"])).is_err());
    }

    #[test]
    fn the_app_list_uses_names_people_know_and_leaves_freefall_out() {
        let c = |pid, names: &[&str]| Candidate {
            binding: TargetBinding { pid, start_time: 1 },
            names: s(names),
        };
        let apps = app_list(vec![
            c(9, &["python3", "Text Editor"]),
            c(4, &["firefox", "Firefox"]),
            c(5, &["python3", "ai.freefall.app"]),
            c(6, &["", " "]),
        ]);
        assert_eq!(apps, [("Firefox".to_string(), 4), ("Text Editor".to_string(), 9)]);
    }
}
