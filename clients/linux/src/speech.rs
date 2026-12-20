//! Spoken `say` replies on Linux, through the system speech service.
//!
//! speech-dispatcher (`spd-say`) is preferred, `espeak-ng` is the fallback;
//! with neither installed the factory returns `None` and replies print
//! only. Lines queue in order: one child process this client owns speaks
//! at a time (`spd-say --wait`, so the child lives exactly as long as its
//! line), and the next queued line starts when it exits. Never a shell:
//! the text is one argv entry after `--`, so a reply starting with `-`
//! cannot become an option. Stopping kills our child and discards the
//! queue; it never runs `spd-say --stop`/`--cancel`, which act on every
//! message in speech-dispatcher, including other apps' speech.
//! Speech is local: the text goes to the OS speech service and nowhere else.

use std::collections::VecDeque;
use std::ffi::OsStr;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};

use freefall_client_core::backend::Speech;

/// Which system speech command speaks, in preference order.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Engine {
    /// speech-dispatcher.
    SpdSay,
    /// espeak-ng, when speech-dispatcher is not installed.
    EspeakNg,
}

impl Engine {
    fn program(self) -> &'static str {
        match self {
            Engine::SpdSay => "spd-say",
            Engine::EspeakNg => "espeak-ng",
        }
    }

    /// The argv for one utterance. `--wait` keeps `spd-say` alive until the
    /// utterance ends, so killing the child stops exactly our speech.
    fn args(self, text: &str) -> Vec<String> {
        match self {
            Engine::SpdSay => vec!["--wait".into(), "--".into(), text.into()],
            Engine::EspeakNg => vec!["--".into(), text.into()],
        }
    }
}

/// The first executable `name` on `path` (a `PATH` value), if any.
fn find_in_path(name: &str, path: &OsStr) -> Option<PathBuf> {
    std::env::split_paths(path)
        .map(|dir| dir.join(name))
        .find(|candidate| is_executable(candidate))
}

#[cfg(unix)]
fn is_executable(path: &Path) -> bool {
    use std::os::unix::fs::PermissionsExt;
    std::fs::metadata(path).is_ok_and(|m| m.is_file() && m.permissions().mode() & 0o111 != 0)
}

#[cfg(not(unix))]
fn is_executable(path: &Path) -> bool {
    path.is_file()
}

/// The speech backend for this machine: the preferred engine found on
/// `path`, speaking queued lines one child process at a time. State sits
/// in a `RefCell` because `Speech::speaking` takes `&self` yet must notice
/// a finished line and start the next queued one while the runner drains
/// playback after the task ends.
pub struct SystemSpeech {
    engine: (Engine, PathBuf),
    state: std::cell::RefCell<Playback>,
}

#[derive(Default)]
struct Playback {
    /// The line playing now, if any.
    child: Option<Child>,
    /// Lines waiting their turn, in arrival order.
    queue: VecDeque<String>,
}

impl SystemSpeech {
    /// The system voice for this machine, or `None` when neither engine is
    /// installed (replies then print only). This is the factory the runner
    /// calls only when a run should speak.
    pub fn system() -> Option<Box<dyn Speech>> {
        Self::detect_in(std::env::var_os("PATH").as_deref().unwrap_or_default())
            .map(|speech| Box::new(speech) as Box<dyn Speech>)
    }

    /// Detect from a given `PATH` value (tests point it at stubs); `None`
    /// when no engine is present.
    pub fn detect_in(path: &OsStr) -> Option<Self> {
        let engine = [Engine::SpdSay, Engine::EspeakNg]
            .into_iter()
            .find_map(|engine| find_in_path(engine.program(), path).map(|program| (engine, program)))?;
        Some(SystemSpeech {
            engine,
            state: std::cell::RefCell::new(Playback::default()),
        })
    }

    /// Which engine will speak, for the disclosure line and tests.
    pub fn engine(&self) -> Engine {
        self.engine.0
    }

    /// Reap a finished line and start the next queued one, so the queue
    /// drains in order and no zombie is left behind. A line whose engine
    /// fails to start is dropped and the queue moves on; the error
    /// surfaces only when nothing ended up playing or queued.
    fn advance(&self) -> Result<(), String> {
        let mut state = self.state.borrow_mut();
        if let Some(child) = &mut state.child
            && child.try_wait().is_ok_and(|status| status.is_some())
        {
            state.child = None;
        }
        let mut first_error = None;
        while state.child.is_none() {
            let Some(text) = state.queue.pop_front() else {
                break;
            };
            let (engine, program) = &self.engine;
            match Command::new(program)
                .args(engine.args(&text))
                .stdin(Stdio::null())
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .spawn()
            {
                Ok(child) => state.child = Some(child),
                Err(e) => {
                    first_error.get_or_insert_with(|| format!("{}: {e}", program.display()));
                }
            }
        }
        match first_error {
            Some(e) if state.child.is_none() && state.queue.is_empty() => Err(e),
            _ => Ok(()),
        }
    }
}

impl Speech for SystemSpeech {
    fn speak(&mut self, text: &str) -> Result<(), String> {
        if text.trim().is_empty() {
            return Ok(());
        }
        self.state.borrow_mut().queue.push_back(text.to_string());
        self.advance()
    }

    fn stop(&mut self) {
        let mut state = self.state.borrow_mut();
        state.queue.clear();
        if let Some(mut child) = state.child.take() {
            // Our child only; never speech-dispatcher's global stop/cancel.
            let _ = child.kill();
            let _ = child.wait();
        }
    }

    fn speaking(&self) -> bool {
        // Draining is driven from here: a finished line starts the next
        // queued one, so two lines queued back to back both play even
        // when the task ends immediately after them.
        let _ = self.advance();
        let state = self.state.borrow();
        state.child.is_some() || !state.queue.is_empty()
    }
}

impl Drop for SystemSpeech {
    fn drop(&mut self) {
        self.stop();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn utterance_argv_never_lets_text_become_an_option() {
        assert_eq!(
            Engine::SpdSay.args("-rf / is not an option"),
            ["--wait", "--", "-rf / is not an option"]
        );
        assert_eq!(Engine::EspeakNg.args("--help"), ["--", "--help"]);
        assert_eq!(
            Engine::SpdSay.args("Done. Two files moved."),
            ["--wait", "--", "Done. Two files moved."]
        );
    }

    #[test]
    fn no_backend_means_no_voice_to_attach() {
        assert!(SystemSpeech::detect_in(OsStr::new("")).is_none());
    }

    /// A stub speech command that records its argv, one line per call.
    /// With `sleep` it then sleeps like a long line; without, it exits at
    /// once like a finished one. No audio, no network.
    #[cfg(unix)]
    fn stub(dir: &Path, name: &str, sleep: bool) -> PathBuf {
        use std::os::unix::fs::PermissionsExt;
        let log = dir.join(format!("{name}.log"));
        let script = dir.join(name);
        std::fs::write(
            &script,
            format!(
                "#!/bin/sh\nprintf '%s\\n' \"$*\" >> '{}'\n{}\n",
                log.display(),
                if sleep { "exec sleep 30" } else { "exit 0" }
            ),
        )
        .unwrap();
        std::fs::set_permissions(&script, std::fs::Permissions::from_mode(0o755)).unwrap();
        log
    }

    #[cfg(unix)]
    fn wait_for_log(log: &Path, lines: usize) -> String {
        for _ in 0..200 {
            if let Ok(text) = std::fs::read_to_string(log)
                && text.lines().count() >= lines
            {
                return text;
            }
            std::thread::sleep(std::time::Duration::from_millis(10));
        }
        panic!("stub log {log:?} never reached {lines} lines");
    }

    #[cfg(unix)]
    #[test]
    fn lines_queue_in_order_and_stop_discards_the_queue() {
        let dir = std::env::temp_dir().join(format!("freefall-speech-test-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let spd_log = stub(&dir, "spd-say", true);
        let espeak_log = stub(&dir, "espeak-ng", true);

        let mut speech = SystemSpeech::detect_in(dir.as_os_str()).unwrap();
        assert_eq!(speech.engine(), Engine::SpdSay);
        assert!(!speech.speaking());

        speech.speak("-leading dash reply").unwrap();
        assert_eq!(wait_for_log(&spd_log, 1), "--wait -- -leading dash reply\n");
        assert!(!espeak_log.exists(), "espeak-ng is only the fallback");
        assert!(speech.speaking());

        // A second line queues behind the first; it does not replace it.
        speech.speak("second reply").unwrap();
        std::thread::sleep(std::time::Duration::from_millis(100));
        assert_eq!(std::fs::read_to_string(&spd_log).unwrap().lines().count(), 1);
        assert!(speech.speaking(), "queued line counts as speaking");
        let pid = speech.state.borrow().child.as_ref().unwrap().id();

        // Stop kills our child and discards the queued line.
        speech.stop();
        assert!(!speech.speaking());
        speech.stop(); // idempotent
        assert!(!Path::new(&format!("/proc/{pid}")).exists(), "child reaped");
        std::thread::sleep(std::time::Duration::from_millis(100));
        assert_eq!(
            std::fs::read_to_string(&spd_log).unwrap().lines().count(),
            1,
            "the queued line never started"
        );

        // Blank lines never reach the backend.
        speech.speak("   ").unwrap();
        assert!(!speech.speaking());

        let _ = std::fs::remove_dir_all(&dir);
    }

    #[cfg(unix)]
    #[test]
    fn queued_lines_drain_in_order_when_each_finishes() {
        let dir = std::env::temp_dir().join(format!("freefall-speech-drain-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let log = stub(&dir, "spd-say", false);

        let mut speech = SystemSpeech::detect_in(dir.as_os_str()).unwrap();
        speech.speak("first line").unwrap();
        speech.speak("second line").unwrap();
        // The runner drains by polling speaking(); both lines must play,
        // in order, even though they were queued back to back.
        for _ in 0..200 {
            if !speech.speaking() {
                break;
            }
            std::thread::sleep(std::time::Duration::from_millis(10));
        }
        assert!(!speech.speaking());
        assert_eq!(wait_for_log(&log, 2), "--wait -- first line\n--wait -- second line\n");

        let _ = std::fs::remove_dir_all(&dir);
    }

    /// A stub whose first line finishes at once and later lines sleep,
    /// so a test can queue a line at the moment the first one ends.
    #[cfg(unix)]
    fn stub_first_line_finishes(dir: &Path, name: &str) -> PathBuf {
        use std::os::unix::fs::PermissionsExt;
        let log = dir.join(format!("{name}.log"));
        let script = dir.join(name);
        std::fs::write(
            &script,
            format!(
                "#!/bin/sh\nprintf '%s\\n' \"$*\" >> '{}'\ncase \"$*\" in *\"first line\"*) exit 0 ;; *) exec sleep 30 ;; esac\n",
                log.display()
            ),
        )
        .unwrap();
        std::fs::set_permissions(&script, std::fs::Permissions::from_mode(0o755)).unwrap();
        log
    }

    #[cfg(unix)]
    #[test]
    fn stop_after_a_line_queued_as_the_first_finishes() {
        let dir = std::env::temp_dir().join(format!("freefall-speech-stop-at-finish-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let log = stub_first_line_finishes(&dir, "spd-say");

        let mut speech = SystemSpeech::detect_in(dir.as_os_str()).unwrap();
        speech.speak("first line").unwrap();
        assert_eq!(wait_for_log(&log, 1), "--wait -- first line\n");

        // Wait until the first child has finished but nothing has noticed
        // yet: no speaking()/advance() poll in between, so the finished
        // child is still the recorded one when the next line arrives.
        for _ in 0..200 {
            let finished = speech
                .state
                .borrow_mut()
                .child
                .as_mut()
                .is_some_and(|child| child.try_wait().is_ok_and(|status| status.is_some()));
            if finished {
                break;
            }
            std::thread::sleep(std::time::Duration::from_millis(10));
        }

        // Queue the second line just as the first finishes: it starts
        // (the finished child is reaped, not mistaken for still playing).
        speech.speak("second line").unwrap();
        assert_eq!(wait_for_log(&log, 2), "--wait -- first line\n--wait -- second line\n");
        assert!(speech.speaking());
        let pid = speech.state.borrow().child.as_ref().unwrap().id();

        // Stop kills that second line and leaves nothing queued or playing;
        // it does not restart either line.
        speech.stop();
        assert!(!speech.speaking());
        speech.stop(); // idempotent
        assert!(!Path::new(&format!("/proc/{pid}")).exists(), "child reaped");
        std::thread::sleep(std::time::Duration::from_millis(100));
        assert_eq!(
            std::fs::read_to_string(&log).unwrap().lines().count(),
            2,
            "stop started no further line"
        );

        let _ = std::fs::remove_dir_all(&dir);
    }

    #[cfg(unix)]
    #[test]
    fn espeak_ng_is_the_fallback_when_spd_say_is_absent() {
        let dir = std::env::temp_dir().join(format!("freefall-speech-fallback-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let log = stub(&dir, "espeak-ng", true);

        let mut speech = SystemSpeech::detect_in(dir.as_os_str()).unwrap();
        assert_eq!(speech.engine(), Engine::EspeakNg);
        speech.speak("fallback reply").unwrap();
        assert_eq!(wait_for_log(&log, 1), "-- fallback reply\n");
        speech.stop();

        let _ = std::fs::remove_dir_all(&dir);
    }
}
