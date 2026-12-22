//! Freefall client for Linux.
//!
//! The session, protocol, safety and privacy rules come from
//! `freefall-client-core`. This crate adds the Linux backends:
//!
//! - X11 ([`x11`]): full screen from the root window (the default); Private
//!   mode pastes only the bound process's own window pixmaps (Composite,
//!   `_NET_WM_PID` plus the /proc start time) onto a black frame, and fails
//!   closed: a window shows only after the Damage extension reports the app
//!   drew into it. Drive-mode input with XTest. Esc twice from XInput2 raw events.
//! - Wayland ([`portal_dbus`]): the ScreenCast portal (monitor source for full
//!   screen, window source for Private mode) with frames from PipeWire
//!   (`pipewire` feature); drive-mode input through the RemoteDesktop portal;
//!   the GlobalShortcuts portal binds a stop shortcut that stops everything.
//! - Accessibility on both ([`atspi`], [`ax`], [`atspi_dbus`]): AT-SPI over
//!   D-Bus, only the target's own connections (pid plus start time), checked
//!   again for every bus name met while walking. Background mode acts through
//!   Action, EditableText and Component.GrabFocus, never the pointer. Password
//!   text is never read. Full-screen sessions do not touch AT-SPI at all.
//!
//! `platform: "linux"` in session.create comes from the client name (core
//! `platform_of`). User input reaches the session through the core runner's
//! `RunHooks.user_events`; acting modes are refused without a working stop
//! monitor.
//!
//! Everything OS-specific is behind `cfg(target_os = "linux")`; the rules
//! (pixels, ownership, paint tracking, the AT-SPI walk, key maps, event
//! mapping, portal parsing) are pure and tested on any OS.

pub mod atspi;
pub mod ax;
pub mod display;
pub mod input;
pub mod keysyms;
pub mod monitor;
pub mod pixels;
pub mod portal;
pub mod proc;
pub mod target;
pub mod windows;

pub mod audio;
pub mod live;

#[cfg(target_os = "linux")]
pub mod atspi_dbus;
#[cfg(target_os = "linux")]
pub mod portal_dbus;
#[cfg(all(target_os = "linux", feature = "pipewire"))]
pub mod pw;
#[cfg(all(target_os = "linux", feature = "pipewire"))]
pub mod pw_audio;
#[cfg(target_os = "linux")]
pub mod x11;

use freefall_client_core::backend::Backends;
use freefall_client_core::consent::Gate;
use freefall_client_core::fakes;
use freefall_client_core::privacy::TargetBinding;
use freefall_client_core::protocol::Mode;
use freefall_client_core::runner::{self, Args, FAKE_TARGET, RunHooks};
use freefall_client_core::session::UserMonitor;

use crate::monitor::ChannelMonitor;

pub const CLIENT_NAME: &str = concat!(
    "freefall-linux/",
    env!("CARGO_PKG_VERSION_MAJOR"),
    ".",
    env!("CARGO_PKG_VERSION_MINOR")
);

/// Shown before the first frame: what is shared, with whom, and how to stop.
pub fn disclosure(a: &Args) -> String {
    let what = match &a.private {
        Some(name) => format!("only the windows of {name} (Private mode)"),
        None => "your full screen (display 1)".into(),
    };
    format!(
        "Freefall is sharing {what} with the brain at {} until this run ends. \
         Press Esc twice to stop everything (on Wayland: the stop shortcut you confirm).",
        a.brain
    )
}

/// The real backends for one run, with the app instance `--private` resolved
/// to and the user-input monitor (None when none could start).
pub struct Real {
    pub backends: Backends,
    pub target: Option<TargetBinding>,
    pub monitor: Option<ChannelMonitor>,
    /// Why no monitor started; folded into the "needs a way to stop" refusal
    /// so a portal error (for example "An app id is required") is visible.
    pub monitor_error: Option<String>,
}

/// Acting modes need a way for the user to stop the agent.
pub fn require_monitor(mode: Mode, monitor: Option<ChannelMonitor>) -> Result<ChannelMonitor, String> {
    match monitor {
        Some(m) => Ok(m),
        None if mode.posts_nothing() => Ok(ChannelMonitor::idle()),
        None => Err(format!(
            "{} mode needs a way to stop the agent (Esc twice on X11, a bound stop shortcut on Wayland), and none is available",
            mode.as_str()
        )),
    }
}

/// The refusal with why the stop monitor did not start (public #906): the
/// portal's own words, such as "An app id is required", instead of only
/// "none is available".
pub fn with_cause(why: String, cause: Option<String>) -> String {
    match cause {
        Some(c) => format!("{why}: {c}"),
        None => why,
    }
}

/// The Linux client's own flag, after the shared ones in `--help`.
pub const MAX_WIDTH_USAGE: &str = "       [--max-width N]  scale screenshots down to at most N px wide (default 1920; \
     1280 helps a slow model on this computer, public #1225)";

/// Smallest and largest `--max-width`.
pub const MAX_WIDTH_RANGE: std::ops::RangeInclusive<u32> = 320..=7680;

/// Take `--max-width N` out of the arguments (the shared parser does not know
/// it): the rest, and the width when given.
pub fn take_max_width(args: Vec<String>) -> Result<(Vec<String>, Option<u32>), String> {
    let mut rest = Vec::with_capacity(args.len());
    let mut width = None;
    let mut it = args.into_iter();
    while let Some(arg) = it.next() {
        if arg != "--max-width" {
            rest.push(arg);
            continue;
        }
        let value = it.next().ok_or("--max-width needs a value")?;
        let w: u32 = value
            .parse()
            .ok()
            .filter(|w| MAX_WIDTH_RANGE.contains(w))
            .ok_or_else(|| {
                format!(
                    "--max-width must be a number from {} to {}",
                    MAX_WIDTH_RANGE.start(),
                    MAX_WIDTH_RANGE.end()
                )
            })?;
        width = Some(w);
    }
    Ok((rest, width))
}

/// Flags only the Linux client takes, taken out of the arguments before the
/// shared parser reads the rest.
#[derive(Debug, Default, Clone, PartialEq, Eq)]
pub struct LinuxFlags {
    /// Keep one Live session open: microphone and screen in, the Live agent acts.
    pub live: bool,
    /// Live model for `--live` (the brain's configured one when unset).
    pub live_provider: Option<String>,
    /// `--seconds` was given (Live runs until stopped, so it is refused there).
    pub seconds_given: bool,
}

pub const LINUX_USAGE: &str = "Linux only: --live [--live-provider SPEC] keeps a hands-free Live session open until \
     Ctrl-C (background mode needs --private)";

/// Take the Linux-only flags out of `args` (a value of another flag, such as
/// `--text --live`, stays a value).
pub fn split_linux_flags(args: &[String]) -> Result<(LinuxFlags, Vec<String>), String> {
    const TAKES_VALUE: [&str; 5] = ["--brain", "--text", "--mode", "--private", "--seconds"];
    let mut flags = LinuxFlags::default();
    let mut rest = Vec::new();
    let mut it = args.iter();
    while let Some(arg) = it.next() {
        match arg.as_str() {
            "--live" => flags.live = true,
            "--live-provider" => {
                let value = it.next().ok_or("--live-provider needs a value")?;
                if value.trim().is_empty() || value.starts_with("--") {
                    return Err("--live-provider needs a provider such as gemini-live:gemini-live-1".into());
                }
                flags.live_provider = Some(value.clone());
            }
            flag => {
                if flag == "--seconds" {
                    flags.seconds_given = true;
                }
                rest.push(arg.clone());
                if TAKES_VALUE.contains(&flag)
                    && let Some(value) = it.next()
                {
                    rest.push(value.clone());
                }
            }
        }
    }
    Ok((flags, rest))
}

/// Refuse Live flag combinations that make no sense, before anything is
/// captured. Drive mode is refused earlier by the shared parser.
pub fn validate_live(a: &Args, flags: &LinuxFlags) -> Result<(), String> {
    if !flags.live {
        return match flags.live_provider {
            Some(_) => Err("--live-provider needs --live".into()),
            None => Ok(()),
        };
    }
    if a.text.is_some() {
        return Err("--live and --text are different kinds of session; use one".into());
    }
    if flags.seconds_given {
        return Err("--live runs until you stop it (Ctrl-C); --seconds does not apply".into());
    }
    if a.mode == Mode::Background && a.private.is_none() {
        return Err("--live in background mode acts in one app only: add --private APP".into());
    }
    Ok(())
}

/// The provider spec sent in `live.start`. `fake-live` is shorthand for the
/// brain's offline scripted provider.
pub fn live_provider_spec(flags: &LinuxFlags) -> Option<String> {
    flags.live_provider.as_ref().map(|p| match p.as_str() {
        "fake-live" => "fake:fixture".to_string(),
        other => other.to_string(),
    })
}

/// What a real Live session shares, shown before anything is captured.
pub fn live_disclosure(a: &Args, provider: Option<&str>) -> String {
    let screen = match &a.private {
        Some(name) => format!("only the windows of {name} (Private mode)"),
        None => "your full screen (display 1)".into(),
    };
    let model = match provider {
        Some(p) => format!("the Live model {p}"),
        None => "the Live model the brain is configured with".into(),
    };
    format!(
        "Live mode keeps the microphone open and shares {screen} with the brain at {} \
         until you stop it. The brain may forward your voice and the screen to {model}, \
         and screenshots to its configured grounding and decision models. On Wayland the \
         window or screen you pick in the portal is what is shared. \
         What you say is shown here as transcript lines. Actions run in {} mode. \
         Stop with Ctrl-C or the stop shortcut (on Wayland: the one you confirm).",
        a.brain,
        a.mode.as_str()
    )
}

/// Ask on the terminal. Anything but an explicit yes, no terminal, or end of
/// input is a no, because a microphone must never open without one.
pub fn confirm_live(
    interactive: bool,
    read_line: impl FnOnce() -> Option<String>,
    mut write: impl FnMut(&str),
) -> Result<(), String> {
    if !interactive {
        return Err("Live mode asks for your yes on a terminal, and none is attached".into());
    }
    write("Start Live mode? [y/N] ");
    match read_line().map(|l| l.trim().to_ascii_lowercase()) {
        Some(answer) if answer == "y" || answer == "yes" => Ok(()),
        _ => Err("Live mode not started".into()),
    }
}

/// Run against the brain with the real Linux backends.
pub fn run_real(a: &Args, output: impl FnMut(String)) -> Result<(), String> {
    let real = real_backends(a.mode, a.private.as_deref())?;
    let monitor = require_monitor(a.mode, real.monitor).map_err(|why| with_cause(why, real.monitor_error))?;
    let hooks = RunHooks {
        // Unused without --private (full screen binds nothing).
        target: real.target.unwrap_or(FAKE_TARGET),
        user_events: user_monitor(monitor),
        // What is shared, printed once the user said yes.
        consent: Some(Gate::terminal(a.yes).sharing(disclosure(a))),
        owner_token: None,
    };
    runner::run_with_output(CLIENT_NAME, a, real.backends, hooks, output)
}

/// The core's `UserMonitor`: the session polls it between brain messages and
/// before every command.
pub fn user_monitor(mut monitor: ChannelMonitor) -> UserMonitor {
    Box::new(move || monitor.drain())
}

type MicStart = Box<dyn FnOnce() -> Result<Box<dyn audio::AudioSource>, String>>;

/// Backends, hooks and microphone for a `--live --fake` run: nothing real is touched.
fn fake_live_parts(a: &Args) -> (Backends, RunHooks, MicStart) {
    let backends = fakes::backends(a.private.as_ref().map(|_| FAKE_TARGET)).0;
    let mic: MicStart = Box::new(|| Ok(Box::new(audio::SyntheticMic::utterances(300, 400, 2))));
    (backends, RunHooks::fake(), mic)
}

/// Real backends for Live: asks first, on the terminal, before anything is captured.
#[cfg(all(target_os = "linux", feature = "pipewire"))]
fn real_live_parts(a: &Args, provider: Option<&str>) -> Result<(Backends, RunHooks, MicStart), String> {
    use std::io::{IsTerminal, Write};
    // Refuse a brain that is not on this machine before anything is asked or opened.
    freefall_client_core::transport::loopback_addr(&a.brain)?;
    eprintln!("{}", live_disclosure(a, provider));
    confirm_live(
        // Both: the disclosure and the question go to stderr, the answer comes from stdin.
        std::io::stdin().is_terminal() && std::io::stderr().is_terminal(),
        || {
            let mut line = String::new();
            match std::io::stdin().read_line(&mut line) {
                Ok(0) | Err(_) => None,
                Ok(_) => Some(line),
            }
        },
        |prompt| {
            eprint!("{prompt}");
            let _ = std::io::stderr().flush();
        },
    )?;
    let real = real_backends(a.mode, a.private.as_deref())?;
    let monitor = require_monitor(a.mode, real.monitor).map_err(|why| with_cause(why, real.monitor_error))?;
    // The typed yes above is this run's consent; the shared screen gate is not used.
    let hooks = RunHooks {
        target: real.target.unwrap_or(FAKE_TARGET),
        user_events: user_monitor(monitor),
        consent: None,
        owner_token: None,
    };
    let mic: MicStart = Box::new(|| Ok(Box::new(pw_audio::PipeWireMic::start()?)));
    Ok((real.backends, hooks, mic))
}

#[cfg(not(all(target_os = "linux", feature = "pipewire")))]
fn real_live_parts(_a: &Args, _provider: Option<&str>) -> Result<(Backends, RunHooks, MicStart), String> {
    Err("Live mode needs PipeWire support. Rebuild with --features pipewire.".into())
}

/// `--live`: one persistent Live session until a stop.
pub fn run_live_session(a: &Args, flags: &LinuxFlags, mut output: impl FnMut(String)) -> Result<(), String> {
    validate_live(a, flags)?;
    let (backends, mut hooks, mic) = if a.fake {
        fake_live_parts(a)
    } else {
        real_live_parts(a, live_provider_spec(flags).as_deref())?
    };
    #[cfg(target_os = "linux")]
    {
        let inner = std::mem::replace(&mut hooks.user_events, Box::new(Vec::new));
        hooks.user_events = monitor::with_stop_flag(inner, monitor::install_ctrl_c());
    }
    let mut c = runner::connect_client(CLIENT_NAME, a, backends, &mut hooks, true)?;
    let created = c.start(std::time::Duration::from_secs(5))?;
    output(format!("session {} with {}", created.session, created.brain));
    let result = live::run_live(
        &mut c,
        live_provider_spec(flags),
        mic,
        live::LiveTimings::default(),
        &mut output,
    );
    let released = c.release_input();
    if !released.is_empty() {
        output(format!("released: {}", released.join(", ")));
    }
    result
}

/// The binary: `--fake` runs the fake backends on any OS; otherwise the real
/// Linux backends (Linux only).
pub fn main() -> i32 {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let (args, max_width) = match take_max_width(args) {
        Ok(split) => split,
        Err(e) => {
            eprintln!("{e}");
            return 2;
        }
    };
    if let Some(width) = max_width {
        pixels::set_frame_width(width);
    }
    let (flags, args) = match split_linux_flags(&args) {
        Ok(parsed) => parsed,
        Err(e) => {
            eprintln!("{e}\n{LINUX_USAGE}");
            return 2;
        }
    };
    let a = match runner::parse_args(&args) {
        Ok(a) => a,
        Err(e) => {
            eprintln!("{e}");
            if e.starts_with("usage:") || e.contains("\nusage:") {
                eprintln!("{MAX_WIDTH_USAGE}\n{LINUX_USAGE}");
            }
            return 2;
        }
    };
    let print = |line: String| println!("{line}");
    if let Err(e) = validate_live(&a, &flags) {
        eprintln!("{e}");
        return 2;
    }
    if flags.live {
        return runner::exit_code(run_live_session(&a, &flags, print));
    }
    // A run without --text only checks the connection: it builds no screen
    // backend at all (on Wayland that would open the screen-share dialog and
    // a PipeWire stream), so the fake ones stand in and no frame is sent.
    let result = if a.fake || a.text.is_none() {
        let backends = fakes::backends(a.private.as_ref().map(|_| FAKE_TARGET)).0;
        runner::run_with_output(CLIENT_NAME, &a, backends, RunHooks::fake(), print)
    } else {
        run_real(&a, print)
    };
    runner::exit_code(result)
}

/// The Linux backends for this session.
pub fn real_backends(mode: Mode, private: Option<&str>) -> Result<Real, String> {
    #[cfg(target_os = "linux")]
    {
        linux::build(mode, private)
    }
    #[cfg(not(target_os = "linux"))]
    {
        let _ = (mode, private);
        Err("the real Linux backends run on Linux only; use --fake here".into())
    }
}

#[cfg(target_os = "linux")]
mod linux {
    use super::*;
    use freefall_client_core::backend::{Accessibility, AxAction, Input};
    use freefall_client_core::privacy::{AxNode, ProcessProbe};
    use freefall_client_core::protocol::AxElement;

    use crate::display::{self, DisplayServer};
    use crate::proc::ProcProbe;
    use crate::target::{self, Candidate};

    /// How long `--private NAME` waits for the app to register on the AT-SPI
    /// bus after `DbusSource::connect` turned accessibility on, and how often
    /// it looks (see [`target::resolve_waiting`]).
    const REGISTER_WAIT: std::time::Duration = std::time::Duration::from_secs(5);
    const REGISTER_POLL: std::time::Duration = std::time::Duration::from_millis(250);

    fn atspi_candidates(src: &mut atspi_dbus::DbusSource, probe: &ProcProbe) -> Vec<Candidate> {
        src.app_names()
            .into_iter()
            .filter_map(|(pid, name)| {
                let start_time = probe.start_time(pid)?;
                let mut names = crate::proc::names(pid);
                names.push(name);
                Some(Candidate {
                    binding: TargetBinding { pid, start_time },
                    names,
                })
            })
            .collect()
    }

    pub fn build(mode: Mode, private: Option<&str>) -> Result<Real, String> {
        let server = display::detect(&|k| std::env::var(k).ok());
        let probe = ProcProbe;
        let (monitor, tx) = ChannelMonitor::new();
        // AT-SPI only in Private mode: full screen reads no app's tree, so it
        // neither connects to the accessibility bus nor turns it on.
        let mut atspi = match private {
            Some(_) => Some(
                atspi_dbus::DbusSource::connect()
                    .map_err(|err| format!("Private mode needs the AT-SPI bus (at-spi2-core): {err}"))?,
            ),
            None => None,
        };
        match server {
            DisplayServer::None => Err("no graphical session (DISPLAY or WAYLAND_DISPLAY is not set)".into()),
            DisplayServer::X11 => {
                let x = x11::X11::connect()?;
                let target = match (private, atspi.as_mut()) {
                    (Some(name), Some(a)) => Some(target::resolve_waiting(name, REGISTER_WAIT, REGISTER_POLL, || {
                        let mut candidates = x.candidates(&probe);
                        candidates.extend(atspi_candidates(a, &probe));
                        candidates
                    })?),
                    _ => None,
                };
                let capture = x11::X11Capture::new(x, target)?;
                let input: Box<dyn Input> = if mode == Mode::Drive {
                    Box::new(x11::XTestInput::new(x11::X11::connect()?)?)
                } else {
                    Box::new(input::ElementsOnly)
                };
                let (monitor, monitor_error) = match x11::start_monitor(tx) {
                    Ok(()) => (Some(monitor), None),
                    Err(err) => (None, Some(err)),
                };
                Ok(Real {
                    backends: Backends {
                        capture: Box::new(capture),
                        ax: ax_backend(atspi),
                        input,
                        probe: Box::new(ProcProbe),
                    },
                    target,
                    monitor,
                    monitor_error,
                })
            }
            DisplayServer::Wayland => {
                let target = match (private, atspi.as_mut()) {
                    (Some(name), Some(a)) => Some(target::resolve_waiting(name, REGISTER_WAIT, REGISTER_POLL, || {
                        atspi_candidates(a, &probe)
                    })?),
                    _ => None,
                };
                let mut session = portal_dbus::Portal::connect()?.start(target.is_some(), mode == Mode::Drive)?;
                let frames = frame_source(session.fd.take().ok_or("no PipeWire remote")?, &session.stream)?;
                let session = std::rc::Rc::new(session);
                let capture = portal_dbus::PortalCapture::new(session.clone(), frames, target);
                let input: Box<dyn Input> = if mode == Mode::Drive {
                    Box::new(portal_dbus::RemoteInput::new(session))
                } else {
                    Box::new(input::ElementsOnly)
                };
                // No bound stop shortcut means no monitor: acting modes are refused.
                let (monitor, monitor_error) = match portal_dbus::start_shortcut_monitor(tx) {
                    Ok(()) => (Some(monitor), None),
                    Err(err) => (None, Some(err)),
                };
                Ok(Real {
                    backends: Backends {
                        capture: Box::new(capture),
                        ax: ax_backend(atspi),
                        input,
                        probe: Box::new(ProcProbe),
                    },
                    target,
                    monitor,
                    monitor_error,
                })
            }
        }
    }

    fn ax_backend(atspi: Option<atspi_dbus::DbusSource>) -> Box<dyn Accessibility> {
        match atspi {
            Some(src) => Box::new(ax::AtspiAx::new(src, Box::new(ProcProbe))),
            None => Box::new(NoAccessibility),
        }
    }

    /// Full screen: no target, so no app's tree is ever read.
    struct NoAccessibility;

    impl Accessibility for NoAccessibility {
        fn tree(&mut self, _t: TargetBinding, _r: [f64; 4], _f: [u32; 2]) -> Result<Vec<AxNode>, String> {
            Ok(Vec::new())
        }
        fn act(&mut self, _t: TargetBinding, _e: &AxElement, _a: &AxAction) -> Result<&'static str, String> {
            Err("no_target_app".into())
        }
    }

    #[cfg(feature = "pipewire")]
    fn frame_source(
        fd: zbus::zvariant::OwnedFd,
        stream: &crate::portal::Stream,
    ) -> Result<Box<dyn portal_dbus::FrameSource>, String> {
        Ok(Box::new(pw::PipeWireFrames::start(fd, stream)?))
    }

    #[cfg(not(feature = "pipewire"))]
    fn frame_source(
        _fd: zbus::zvariant::OwnedFd,
        _stream: &crate::portal::Stream,
    ) -> Result<Box<dyn portal_dbus::FrameSource>, String> {
        Err("this build has no PipeWire support (Wayland capture); rebuild with --features pipewire".into())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use freefall_client_core::protocol::platform_of;

    fn s(v: &[&str]) -> Vec<String> {
        v.iter().map(|x| x.to_string()).collect()
    }

    #[test]
    fn max_width_is_taken_out_before_the_shared_parser() {
        // public #1225: a slow local model answers with smaller screenshots.
        let (rest, width) = take_max_width(s(&["--mode", "guide", "--max-width", "1280", "--text", "hi"])).unwrap();
        assert_eq!(rest, s(&["--mode", "guide", "--text", "hi"]));
        assert_eq!(width, Some(1280));
        assert!(runner::parse_args(&rest).is_ok(), "the shared parser never sees it");
        let (rest, width) = take_max_width(s(&["--fake"])).unwrap();
        assert_eq!((rest, width), (s(&["--fake"]), None));
        // The last one wins, as for the shared flags.
        assert_eq!(
            take_max_width(s(&["--max-width", "800", "--max-width", "960"]))
                .unwrap()
                .1,
            Some(960)
        );
        for bad in [
            &["--max-width"][..],
            &["--max-width", "0"],
            &["--max-width", "100"],
            &["--max-width", "wide"],
        ] {
            assert!(take_max_width(s(bad)).is_err(), "{bad:?}");
        }
        assert!(MAX_WIDTH_USAGE.contains("--max-width"));
    }

    #[test]
    fn the_frame_width_defaults_to_1920_and_follows_the_flag() {
        assert_eq!(pixels::MAX_FRAME_WIDTH, 1920);
        let before = pixels::frame_width();
        pixels::set_frame_width(1280);
        let canvas = pixels::Canvas::black(1920, 1080);
        let fitted = canvas.fit_width(pixels::frame_width());
        assert_eq!((fitted.width, fitted.height), (960, 540), "a whole factor: 1920 / 2");
        pixels::set_frame_width(before);
    }

    #[test]
    fn client_name_reports_the_package_release() {
        let release = CLIENT_NAME.strip_prefix("freefall-linux/").unwrap();
        assert!(release.split('.').eq(env!("CARGO_PKG_VERSION").split('.').take(2)));
    }

    #[test]
    fn disclosure_platform_and_the_stop_monitor_rule() {
        let full = runner::parse_args(&["--fake".to_string()]).unwrap();
        assert!(disclosure(&full).contains("full screen") && disclosure(&full).contains("Esc twice"));
        let private = runner::parse_args(&["--private".to_string(), "gedit".to_string()]).unwrap();
        assert!(disclosure(&private).contains("only the windows of gedit"));
        assert_eq!(platform_of(CLIENT_NAME), Some("linux"));
        assert!(require_monitor(Mode::DryRun, None).is_ok());
        assert!(require_monitor(Mode::Guide, None).is_ok());
        assert!(
            require_monitor(Mode::Background, None)
                .unwrap_err()
                .contains("stop the agent")
        );
        assert!(require_monitor(Mode::Background, Some(ChannelMonitor::new().0)).is_ok());
        // public #906: the portal's reason reaches the refusal.
        let why = require_monitor(Mode::Background, None).unwrap_err();
        let full = with_cause(why.clone(), Some("An app id is required".into()));
        assert!(
            full.starts_with(&why) && full.ends_with(": An app id is required"),
            "{full}"
        );
        assert_eq!(with_cause(why.clone(), None), why);
        let (m, tx) = ChannelMonitor::new();
        let mut poll = user_monitor(m);
        tx.send(monitor::Signal::Stop).unwrap();
        let events = poll();
        assert_eq!(events.len(), 2, "a stop reaches the session as Esc twice");
        assert!(poll().is_empty());
        #[cfg(not(target_os = "linux"))]
        assert!(real_backends(Mode::DryRun, None).err().unwrap().contains("Linux only"));
    }

    #[test]
    fn a_dry_run_without_a_stop_monitor_keeps_running() {
        use freefall_client_core::safety::Decision;
        use freefall_client_core::transport::{Transport, mem_pair};
        use freefall_client_core::{Client, ClientConfig};
        use std::time::Duration;

        // Wayland without GlobalShortcuts, or a cancelled bind dialog: no monitor.
        for mode in [Mode::DryRun, Mode::Guide] {
            let (client_end, mut brain) = mem_pair();
            let created = r#"{"type":"session.created","id":"e","session":"s_1","ts":1.0,"data":{"session":"s_1","brain":"freefall/0.2"}}"#;
            brain.send_text(created.into()).unwrap();
            let mut cfg = ClientConfig::new(CLIENT_NAME);
            cfg.mode = mode;
            let mut c = Client::new(cfg, client_end, fakes::backends(None).0);
            c.set_user_monitor(user_monitor(require_monitor(mode, None).unwrap()));
            c.start(Duration::from_secs(1)).unwrap();
            for frame in 1..=3 {
                assert_eq!(
                    c.poll_user().unwrap(),
                    Decision::Ignore,
                    "{} poll {frame}",
                    mode.as_str()
                );
                assert!(c.capture_once().unwrap(), "{} frame {frame} sent", mode.as_str());
            }
            assert!(!c.stopped());
        }
    }
    fn argv(a: &[&str]) -> Vec<String> {
        a.iter().map(|s| s.to_string()).collect()
    }

    fn live_args(a: &[&str]) -> Result<(Args, LinuxFlags), String> {
        let (flags, rest) = split_linux_flags(&argv(a))?;
        let args = runner::parse_args(&rest)?;
        validate_live(&args, &flags)?;
        Ok((args, flags))
    }

    #[test]
    fn parses_live_flags_and_keeps_flag_like_values() {
        let (flags, rest) =
            split_linux_flags(&argv(&["--live", "--live-provider", "gemini-live:x", "--fake"])).unwrap();
        assert!(flags.live && !flags.seconds_given);
        assert_eq!(flags.live_provider.as_deref(), Some("gemini-live:x"));
        assert_eq!(rest, argv(&["--fake"]));
        // A value that looks like a flag stays a value of its own flag.
        let (flags, rest) = split_linux_flags(&argv(&["--text", "--live"])).unwrap();
        assert!(!flags.live);
        assert_eq!(rest, argv(&["--text", "--live"]));
        assert!(split_linux_flags(&argv(&["--live-provider"])).is_err());
        assert!(split_linux_flags(&argv(&["--live-provider", "--fake"])).is_err());
        let (flags, _) = split_linux_flags(&argv(&["--seconds", "5"])).unwrap();
        assert!(flags.seconds_given);
    }

    #[test]
    fn live_refuses_flag_combinations_that_make_no_sense() {
        assert!(live_args(&["--live", "--fake"]).is_ok());
        assert!(live_args(&["--live", "--mode", "guide"]).is_ok());
        assert!(live_args(&["--live", "--mode", "background", "--private", "gedit"]).is_ok());
        assert!(live_args(&["--live", "--text", "hi"]).unwrap_err().contains("--text"));
        assert!(
            live_args(&["--live", "--seconds", "5"])
                .unwrap_err()
                .contains("--seconds")
        );
        assert!(
            live_args(&["--live", "--mode", "background"])
                .unwrap_err()
                .contains("--private")
        );
        assert!(live_args(&["--live", "--mode", "drive"]).unwrap_err().contains("drive"));
        assert!(
            live_args(&["--live-provider", "x"])
                .unwrap_err()
                .contains("needs --live")
        );
        // Without --live nothing changes.
        assert!(live_args(&["--text", "hi", "--fake"]).is_ok());
    }

    #[test]
    fn fake_live_is_the_scripted_offline_provider() {
        let flags = |p: Option<&str>| LinuxFlags {
            live: true,
            live_provider: p.map(str::to_string),
            ..LinuxFlags::default()
        };
        assert_eq!(
            live_provider_spec(&flags(Some("fake-live"))).as_deref(),
            Some("fake:fixture")
        );
        assert_eq!(
            live_provider_spec(&flags(Some("gemini-live:m"))).as_deref(),
            Some("gemini-live:m")
        );
        assert_eq!(live_provider_spec(&flags(None)), None);
    }

    #[test]
    fn live_needs_an_explicit_yes_on_a_terminal() {
        let ask = |interactive: bool, answer: Option<&str>| {
            let mut shown = String::new();
            let r = confirm_live(interactive, || answer.map(str::to_string), |p| shown.push_str(p));
            (r, shown)
        };
        assert!(ask(true, Some("y\n")).0.is_ok());
        assert!(ask(true, Some(" YES ")).0.is_ok());
        for no in [Some("n"), Some(""), Some("yess"), Some("sure"), None] {
            assert!(ask(true, no).0.is_err(), "{no:?}");
        }
        let (r, shown) = ask(false, Some("y"));
        assert!(r.unwrap_err().contains("terminal"), "no terminal means no");
        assert!(shown.is_empty(), "nothing is asked when it cannot be answered");
        let a = runner::parse_args(&argv(&["--private", "gedit"])).unwrap();
        let text = live_disclosure(&a, Some("gemini-live:m"));
        assert!(text.contains("microphone") && text.contains("gedit") && text.contains("Ctrl-C"));
        assert!(text.contains("gemini-live:m") && text.contains("transcript"));
    }

    #[cfg(not(all(target_os = "linux", feature = "pipewire")))]
    #[test]
    fn a_real_live_run_without_pipewire_fails_before_any_capture() {
        let (a, flags) = live_args(&["--live"]).unwrap();
        let err = run_live_session(&a, &flags, |_| {}).unwrap_err();
        assert!(err.contains("PipeWire"), "{err}");
    }
}
