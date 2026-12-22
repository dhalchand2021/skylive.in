//! Private stdio companion to Freefall.exe. The terminal client keeps its
//! existing entry point, consent prompts and default-deny confirmations.
#[cfg(windows)]
fn main() -> Result<(), String> {
    use freefall_client_core::{fakes, protocol::Mode, runner, session::desktop};
    use freefall_windows::{CLIENT_NAME, win};

    let args = runner::parse_args(&std::env::args().skip(1).collect::<Vec<_>>())?;
    if args.fake {
        if args.mode != Mode::DryRun || args.private.is_some() {
            return Err("Practice requires a simulated dry run".into());
        }
        return desktop::run(CLIENT_NAME, args, fakes::backends(None).0, None, Box::new(Vec::new));
    }
    win::init()?;
    let target = args.private.as_deref().map(win::find_target).transpose()?;
    let backends = win::backends(target, args.mode == Mode::Background)?;
    let monitor = win::monitor::Monitor::start()?;
    desktop::run(CLIENT_NAME, args, backends, target, Box::new(move || monitor.drain()))
}

#[cfg(not(windows))]
fn main() {
    eprintln!("The desktop host requires Windows.");
}
