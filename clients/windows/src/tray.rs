//! The tray app's decisions, OS-neutral and tested on any OS.
//!
//! `freefall-tray` sits in the notification area. The talk shortcut
//! (Ctrl+Shift+Space) or a click on the icon opens the Ask window: type a
//! request, pick a mode, press Enter. Each request runs one session with the
//! same runner and backends as `freefall-windows`, on a worker thread, and
//! its lines go to the window's log. The Win32 side is `win::tray`.
//!
//! Drive mode moves the real mouse and keyboard. The tray offers it only
//! after the user says yes in its consent dialog (once per run, never saved);
//! the command-line client still refuses it.

use std::ffi::OsString;
use std::path::PathBuf;

use freefall_client_core::protocol::{DEFAULT_BRAIN_URL, Mode};
use freefall_client_core::runner::{self, Args};
use freefall_client_core::safety::{UserEvent, UserEventKind};

/// The talk shortcut, as shown in the window and the tray menu.
/// Ctrl+Space alone switches the input language on many Windows setups.
pub const HOTKEY_LABEL: &str = "Ctrl+Shift+Space";

/// How long one request may run before the tray gives up on it.
pub const TASK_SECONDS: u64 = 120;

/// Push to talk: the microphone rate the brain expects (PCM16 mono).
pub const MIC_RATE: u32 = 24_000;
/// 40 ms of audio per media frame, as on macOS.
pub const CHUNK_BYTES: usize = MIC_RATE as usize * 2 * 40 / 1000;
/// Held shorter than this, the talk shortcut is a tap: it opens the Ask
/// window and nothing recorded is sent.
pub const TAP_MS: u64 = 300;

/// The longest a confirmation waits for a click before it answers no, as
/// on macOS (Settings > Countdown, 1-10 s). The brain's own countdown (60 s)
/// is only a backstop.
pub const CONFIRM_MAX_S: u64 = 10;
/// Allow ignores clicks for this long after the prompt appears, so a click
/// meant for something else never approves a step the user has not read.
pub const CONFIRM_ARM_MS: u64 = 700;

/// The modes the tray offers, in the order of its radio buttons.
pub const MODES: [(Mode, &str); 4] = [
    (Mode::DryRun, "Dry-run (shows what it would do)"),
    (Mode::Background, "Background (acts inside the app, pointer stays put)"),
    (Mode::Guide, "Guide (explains and points, never acts)"),
    (Mode::Drive, "Drive (moves your mouse and types; asks you first)"),
];

/// The consent dialog shown the first time Drive is picked in a run.
pub const DRIVE_CONSENT_TITLE: &str = "Let Freefall drive?";
pub const DRIVE_CONSENT_TEXT: &str = "In Drive mode Freefall moves your real mouse and types with your keyboard, \
    in whatever app it plans to use (in the Private app only, if you name one).\n\n\
    Moving the mouse or typing yourself takes over; Esc twice stops everything. \
    Risky steps still ask you first.\n\n\
    Allow Drive until Freefall quits?";

/// The runner's arguments for one request typed in the Ask window. Goes
/// through the runner's own parser, so the tray can never ask for something
/// the command line would refuse (a blank request). Drive is the one
/// exception, and only with the user's consent from the dialog.
pub fn request_args(text: &str, mode: Mode, private: Option<&str>, drive_consent: bool) -> Result<Args, String> {
    let text = text.trim();
    if text.is_empty() {
        return Err("Type a request first.".into());
    }
    let mut args = vec![
        "--brain".to_string(),
        DEFAULT_BRAIN_URL.to_string(),
        "--text".to_string(),
        text.to_string(),
        "--mode".to_string(),
        mode_flag(parsed_mode(mode)).to_string(),
        "--seconds".to_string(),
        TASK_SECONDS.to_string(),
    ];
    if let Some(app) = private.map(str::trim).filter(|a| !a.is_empty()) {
        args.push("--private".into());
        args.push(app.trim_end_matches(".exe").to_string());
    }
    with_drive(runner::parse_args(&args)?, mode, drive_consent)
}

/// The command-line parser refuses Drive; the tray parses as Dry-run and
/// switches to Drive afterwards, only with consent.
fn parsed_mode(mode: Mode) -> Mode {
    if mode == Mode::Drive { Mode::DryRun } else { mode }
}

fn with_drive(mut a: Args, mode: Mode, consent: bool) -> Result<Args, String> {
    if mode == Mode::Drive {
        if !consent {
            return Err("Drive needs your OK first: pick Drive again and answer Yes.".into());
        }
        a.mode = Mode::Drive;
        a.drive_consent = true;
    }
    Ok(a)
}

fn mode_flag(mode: Mode) -> &'static str {
    match mode {
        Mode::DryRun => "dry-run",
        Mode::Background => "background",
        Mode::Guide => "guide",
        Mode::Drive => "drive",
    }
}

/// The runner's arguments for a push-to-talk request: the mode and Private
/// app from the Ask window, no text (the brain transcribes the audio).
pub fn voice_args(mode: Mode, private: Option<&str>, drive_consent: bool) -> Result<Args, String> {
    let mut args = vec![
        "--brain".to_string(),
        DEFAULT_BRAIN_URL.to_string(),
        "--mode".to_string(),
        mode_flag(parsed_mode(mode)).to_string(),
        "--seconds".to_string(),
        TASK_SECONDS.to_string(),
    ];
    if let Some(app) = private.map(str::trim).filter(|a| !a.is_empty()) {
        args.push("--private".into());
        args.push(app.trim_end_matches(".exe").to_string());
    }
    with_drive(runner::parse_args(&args)?, mode, drive_consent)
}

/// Said before a push-to-talk run, after the screen disclosure: where the
/// voice goes.
pub const VOICE_DISCLOSURE: &str = "While you hold the talk shortcut, your voice goes to the brain, \
    which sends it to the speech-to-text service it is set up with (or a speech model on this PC).";

/// Microphone audio in [`CHUNK_BYTES`] pieces; the rest waits for more, or
/// for [`Chunker::flush`] when the keys are let go.
#[derive(Debug, Default)]
pub struct Chunker {
    pending: Vec<u8>,
}

impl Chunker {
    pub fn push(&mut self, pcm: &[u8]) -> Vec<Vec<u8>> {
        self.pending.extend_from_slice(pcm);
        let whole = self.pending.len() / CHUNK_BYTES * CHUNK_BYTES;
        let out = self.pending[..whole].chunks(CHUNK_BYTES).map(<[u8]>::to_vec).collect();
        self.pending.drain(..whole);
        out
    }

    /// What is left, cut to whole samples.
    pub fn flush(&mut self) -> Option<Vec<u8>> {
        let mut rest = std::mem::take(&mut self.pending);
        rest.truncate(rest.len() / 2 * 2);
        (!rest.is_empty()).then_some(rest)
    }
}

/// After the talk keys are let go: how much audio went to the brain, and
/// for how long the keys were held. The two match when the microphone runs
/// at [`MIC_RATE`].
pub fn recorded_line(bytes: usize, held: std::time::Duration) -> String {
    let seconds = bytes as f64 / (MIC_RATE as f64 * 2.0);
    format!("Recorded {seconds:.1} s of audio (held {:.1} s).", held.as_secs_f64())
}

/// A microphone failure in words the user can act on. `code` is the HRESULT.
pub fn mic_error(code: i32, message: &str) -> String {
    const E_ACCESSDENIED: i32 = 0x8007_0005_u32 as i32;
    const E_NOTFOUND: i32 = 0x8007_0490_u32 as i32;
    const AUDCLNT_E_DEVICE_INVALIDATED: i32 = 0x8889_0004_u32 as i32;
    const AUDCLNT_E_DEVICE_IN_USE: i32 = 0x8889_000A_u32 as i32;
    match code {
        E_ACCESSDENIED => "Windows blocked the microphone. Turn on Settings > Privacy & security > Microphone > \
            \"Let desktop apps access your microphone\", then try again."
            .into(),
        E_NOTFOUND => "No microphone found. Plug one in or pick one in Settings > System > Sound > Input.".into(),
        AUDCLNT_E_DEVICE_INVALIDATED => "The microphone was unplugged or switched off.".into(),
        AUDCLNT_E_DEVICE_IN_USE => "Another app is using the microphone exclusively. Close it and try again.".into(),
        _ => format!("microphone error 0x{:08X}: {}", code as u32, message.trim()),
    }
}

/// Seconds the tray's prompt waits: the brain's countdown, at most
/// [`CONFIRM_MAX_S`], at least 1.
pub fn confirm_seconds(countdown_s: f64) -> u64 {
    if !countdown_s.is_finite() {
        return CONFIRM_MAX_S;
    }
    (countdown_s.floor() as i64).clamp(1, CONFIRM_MAX_S as i64) as u64
}

/// The prompt line: what Freefall wants to do, and when it gives up.
pub fn confirm_label(summary: &str, seconds_left: u64) -> String {
    let what: String = summary.trim().chars().take(160).collect();
    format!("Allow this step? {what}  (no in {seconds_left} s)")
}

/// The consent question for a dialog: the core's words without the terminal's
/// "Press Enter ..." ending, which a Yes / No box replaces.
pub fn consent_question(question: &str) -> String {
    let body = match question.find(" Press Enter") {
        Some(i) => &question[..i],
        None => question.trim_end(),
    };
    format!("{body}\n\nAccept? Freefall asks again only if the recipients change.")
}

/// What Stop feeds the session: Esc twice from the user (tag 0,
/// not the agent's own tag), the same stop the keyboard hooks report.
pub fn stop_events(t: f64) -> Vec<UserEvent> {
    let esc = UserEvent {
        kind: UserEventKind::KeyDown { escape: true },
        tag: 0,
        t,
    };
    vec![esc, esc]
}

/// The Python the tray starts its brain with: the MSI's bundled brain
/// (`brain::bundled_python`), else, for a source build, the Python named in
/// `FREEFALL_PYTHON` (a venv with the brain installed). None: the tray
/// starts no brain and uses one that already listens, unverified.
pub fn brain_python(bundled: Option<PathBuf>, from_env: Option<OsString>) -> Option<PathBuf> {
    bundled.or_else(|| from_env.filter(|p| !p.is_empty()).map(PathBuf::from))
}

/// The variable a source build names its brain's Python in.
pub const PYTHON_ENV: &str = "FREEFALL_PYTHON";

/// Logged when the tray uses a brain it did not start.
pub const UNVERIFIED_BRAIN: &str = "Using the Freefall brain already running at this address. \
    The tray did not start it, so it cannot prove it is yours: Drive is refused unless that brain's \
    config allows it (drive_allowed), and a brain another Freefall started (one left from an earlier \
    tray, say) refuses this tray altogether. Stop that brain and ask again to let the tray start its own.";

/// Logged when there is no brain Python to start.
pub const NO_BRAIN_PYTHON: &str = "No brain to start here: no bundled brain next to the tray, and \
    FREEFALL_PYTHON is not set. Using whatever brain listens, unverified.";

/// A run error that says the brain stopped answering while still running:
/// it took nothing for a while, or (unless `fresh`: the brain was started
/// for this run and may still be loading) a session's handshake timed out.
/// Other handshake failures mean the brain answered.
pub fn brain_is_stuck(error: &str, fresh: bool) -> bool {
    error.starts_with(freefall_client_core::transport::STOPPED_READING)
        || (!fresh && error.starts_with("handshake failed") && error.contains("timed out"))
}

/// A run's line saying a stop could not reach the brain because it stopped
/// reading (the session's log, prefixed "log: ").
pub fn brain_not_told(line: &str) -> bool {
    line.strip_prefix("log: ")
        .and_then(|l| l.strip_prefix(freefall_client_core::session::BRAIN_NOT_TOLD))
        .is_some_and(|e| e.starts_with(freefall_client_core::transport::STOPPED_READING))
}

/// Logged after the tray stopped a brain that stopped answering.
pub const STUCK_BRAIN_STOPPED: &str =
    "The tray stopped its brain, which had stopped answering. The next request starts a new one.";

/// The last line of a run in the log.
pub fn outcome_line(result: &Result<(), String>, user_stopped: bool) -> String {
    match result {
        // The runner ends a run the user stopped (Esc twice, a spoken
        // "stop") without an error; it is still not done.
        Ok(()) if user_stopped => "Stopped by you.".into(),
        Ok(()) => "Done.".into(),
        Err(e) if e.starts_with("cannot reach the brain") => format!(
            "No brain answered at {DEFAULT_BRAIN_URL} ({e}). Start one with `freefall serve`, \
             or set {PYTHON_ENV} to a Python with the brain installed so the tray starts its own, then ask again."
        ),
        Err(e) => format!("Stopped: {e}"),
    }
}

/// A run's line saying the user stopped it (the runner's wording).
pub fn is_user_stop(line: &str) -> bool {
    line.starts_with("stopped: ") || line == "heard: stop"
}

/// The Ask window's log: the newest lines, Windows line endings, capped so
/// the edit control never grows without end.
#[derive(Debug, Default)]
pub struct Log {
    lines: Vec<String>,
}

impl Log {
    pub const MAX_LINES: usize = 500;

    pub fn push(&mut self, line: &str) {
        // One entry per physical line, so the cap counts what is shown.
        for part in line.split(['\r', '\n']).filter(|p| !p.is_empty()) {
            self.lines.push(part.to_string());
        }
        let over = self.lines.len().saturating_sub(Self::MAX_LINES);
        self.lines.drain(..over);
    }

    pub fn text(&self) -> String {
        self.lines.join("\r\n")
    }

    pub fn len(&self) -> usize {
        self.lines.len()
    }

    pub fn is_empty(&self) -> bool {
        self.lines.is_empty()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use freefall_client_core::safety::{Decision, InputArbiter};

    #[test]
    fn a_request_becomes_the_runners_arguments() {
        assert!(
            request_args("open notepad", Mode::Background, None, false).is_err(),
            "background acts on one app: it needs the Private box"
        );
        let a = request_args("  open notepad ", Mode::Background, Some("notepad"), false).unwrap();
        assert_eq!(a.text.as_deref(), Some("open notepad"));
        assert_eq!(a.mode, Mode::Background);
        assert_eq!(a.brain, DEFAULT_BRAIN_URL);
        assert_eq!(a.seconds, TASK_SECONDS);
        assert!(!a.fake, "the tray uses the real backends");
        assert_eq!(a.private.as_deref(), Some("notepad"));
        assert!(!a.yes, "the tray asks its own consent, never --yes");
    }

    #[test]
    fn private_mode_takes_the_executable_name() {
        let a = request_args("hi", Mode::DryRun, Some(" notepad.exe "), false).unwrap();
        assert_eq!(a.private.as_deref(), Some("notepad"));
        let blank = request_args("hi", Mode::DryRun, Some("  "), false).unwrap();
        assert_eq!(blank.private, None);
    }

    #[test]
    fn blank_requests_are_refused_and_drive_needs_consent() {
        assert!(request_args("   ", Mode::DryRun, None, true).is_err());
        assert!(
            request_args("go", Mode::Drive, None, false).is_err(),
            "drive waits for consent"
        );
        let a = request_args("go", Mode::Drive, Some("notepad"), true).unwrap();
        assert_eq!(
            (a.mode, a.drive_consent, a.private.as_deref()),
            (Mode::Drive, true, Some("notepad"))
        );
        // Consent means nothing outside Drive.
        let b = request_args("go", Mode::Background, Some("notepad"), true).unwrap();
        assert_eq!((b.mode, b.drive_consent), (Mode::Background, false));
        // The command line still never drives.
        assert!(runner::parse_args(&["--mode".into(), "drive".into()]).is_err());
    }

    #[test]
    fn the_consent_question_drops_the_terminal_instructions() {
        let q = consent_question(
            "Freefall sends your screen ... to gemini. No screen is sent before you accept. \
             Press Enter to accept, or type n and Enter to stop: ",
        );
        assert!(q.starts_with("Freefall sends your screen ... to gemini. No screen is sent before you accept."));
        assert!(!q.contains("Press Enter") && q.contains("Accept?"));
    }

    #[test]
    fn stop_is_esc_twice_from_the_user() {
        let mut arbiter = InputArbiter::new();
        let decisions: Vec<_> = stop_events(10.0)
            .into_iter()
            .map(|e| arbiter.observe(e, true))
            .collect();
        assert_eq!(decisions.last(), Some(&Decision::KillAll));
    }

    #[test]
    fn the_bundled_brain_comes_first_then_freefall_python() {
        let bundled = PathBuf::from(r"C:\Freefall\brain\python\python.exe");
        let venv = OsString::from(r"C:\ft\venv\Scripts\python.exe");
        assert_eq!(brain_python(Some(bundled.clone()), Some(venv.clone())), Some(bundled));
        assert_eq!(brain_python(None, Some(venv.clone())), Some(PathBuf::from(venv)));
        assert_eq!(brain_python(None, Some(OsString::new())), None, "blank is unset");
        assert_eq!(brain_python(None, None), None);
    }

    #[test]
    fn voice_args_carry_mode_and_private_app_but_no_text() {
        let a = voice_args(Mode::Guide, Some("notepad.exe"), false).unwrap();
        assert_eq!(
            (a.mode, a.text.as_deref(), a.private.as_deref()),
            (Mode::Guide, None, Some("notepad"))
        );
        assert_eq!(a.seconds, TASK_SECONDS);
        assert!(voice_args(Mode::Drive, None, false).is_err(), "drive waits for consent");
        assert_eq!(voice_args(Mode::Drive, None, true).unwrap().mode, Mode::Drive);
    }

    #[test]
    fn audio_goes_out_in_40_ms_chunks_and_the_tail_on_release() {
        assert_eq!(CHUNK_BYTES, 1920);
        let mut c = Chunker::default();
        assert!(c.push(&[1; 1000]).is_empty());
        let out = c.push(&[2; 3000]);
        assert_eq!(out.len(), 2);
        assert!(out.iter().all(|ch| ch.len() == CHUNK_BYTES));
        assert_eq!(out[0][..1000], [1; 1000]);
        assert_eq!(c.flush().map(|t| t.len()), Some(4000 - 2 * CHUNK_BYTES));
        assert_eq!(c.flush(), None);
        c.push(&[5; 3]);
        assert_eq!(c.flush(), Some(vec![5, 5]), "whole samples only");
    }

    #[test]
    fn the_recorded_line_compares_audio_with_hold_time() {
        assert_eq!(
            recorded_line(48_000 * 2, std::time::Duration::from_millis(2_040)),
            "Recorded 2.0 s of audio (held 2.0 s)."
        );
    }

    #[test]
    fn confirmations_wait_at_most_ten_seconds_and_say_what_they_allow() {
        assert_eq!(confirm_seconds(60.0), CONFIRM_MAX_S);
        assert_eq!(confirm_seconds(3.7), 3);
        assert_eq!(confirm_seconds(0.0), 1);
        assert_eq!(confirm_seconds(f64::NAN), CONFIRM_MAX_S);
        assert_eq!(
            confirm_label(" press return (send) ", 7),
            "Allow this step? press return (send)  (no in 7 s)"
        );
        assert!(confirm_label(&"x".repeat(500), 1).len() < 200);
    }

    #[test]
    fn microphone_errors_say_what_to_do() {
        assert!(mic_error(0x8007_0005_u32 as i32, "Access is denied.").contains("Let desktop apps access"));
        assert!(mic_error(0x8007_0490_u32 as i32, "").contains("No microphone"));
        assert_eq!(
            mic_error(0x8000_4005_u32 as i32, " boom "),
            "microphone error 0x80004005: boom"
        );
    }

    #[test]
    fn outcomes_say_what_to_do_next() {
        assert_eq!(outcome_line(&Ok(()), false), "Done.");
        assert_eq!(outcome_line(&Ok(()), true), "Stopped by you.");
        assert!(is_user_stop("stopped: Esc pressed twice") && is_user_stop("heard: stop"));
        assert!(!is_user_stop("heard: stop the music") && !is_user_stop("Stopped: task stopped"));
        assert!(
            outcome_line(&Err("cannot reach the brain: connection refused".into()), false).contains("freefall serve")
        );
        assert_eq!(
            outcome_line(&Err("task stopped".into()), false),
            "Stopped: task stopped"
        );
    }

    #[test]
    fn a_brain_that_stopped_answering_is_recognised() {
        use freefall_client_core::session::BRAIN_NOT_TOLD;
        use freefall_client_core::transport::STOPPED_READING;
        let stopped_reading =
            format!("{STOPPED_READING} (it took nothing for 10.0 s; it may be hung), so this run ends");
        assert!(brain_is_stuck(&stopped_reading, true) && brain_is_stuck(&stopped_reading, false));
        let timed_out = "handshake failed: IO error: timed out";
        assert!(brain_is_stuck(timed_out, false));
        assert!(
            !brain_is_stuck(timed_out, true),
            "a brain still loading gets another chance"
        );
        assert!(
            !brain_is_stuck("handshake failed: HTTP error: 403", false),
            "it answered"
        );
        assert!(!brain_is_stuck("task stopped", false) && !brain_is_stuck("cannot reach the brain: refused", false));
        assert!(brain_not_told(&format!("log: {BRAIN_NOT_TOLD}{stopped_reading}")));
        assert!(!brain_not_told(&format!("log: {BRAIN_NOT_TOLD}peer gone")));
        assert!(!brain_not_told(&stopped_reading));
    }

    #[test]
    fn the_log_keeps_the_newest_lines() {
        let mut log = Log::default();
        assert!(log.is_empty());
        log.push("a\nb");
        assert_eq!(log.text(), "a\r\nb");
        for i in 0..Log::MAX_LINES + 10 {
            log.push(&format!("line {i}"));
        }
        assert_eq!(log.len(), Log::MAX_LINES);
        assert!(log.text().ends_with(&format!("line {}", Log::MAX_LINES + 9)));
        assert!(!log.text().contains("\r\nb\r\n"));
    }
}
