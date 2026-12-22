//! Speech output for `say` replies on Linux (issue #161).
//!
//! No new dependency: it drives a tool already on the machine,
//! `speech-dispatcher`'s `spd-say` first, else `espeak-ng`, else `espeak`.
//! `speak` returns at once and the child speaks in the background; `stop`
//! kills it and, for speech-dispatcher, clears its queue with `spd-say -S`.
//! With none of the tools installed the client stays silent, as it did before.
//!
//! The selection and argument rules are pure, so they are tested on any OS.

use std::io::Write;
use std::process::{Child, Command, Stdio};

use freefall_client_core::backend::Speech;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Backend {
    SpeechDispatcher,
    EspeakNg,
    Espeak,
}

impl Backend {
    pub fn program(self) -> &'static str {
        match self {
            Backend::SpeechDispatcher => "spd-say",
            Backend::EspeakNg => "espeak-ng",
            Backend::Espeak => "espeak",
        }
    }
}

/// The tools in the order they are tried.
pub const ORDER: [Backend; 3] = [Backend::SpeechDispatcher, Backend::EspeakNg, Backend::Espeak];

/// Picks the first backend `has` finds, in [`ORDER`].
pub fn pick(has: impl Fn(&str) -> bool) -> Option<Backend> {
    ORDER.into_iter().find(|b| has(b.program()))
}

/// Whether `name` is an executable file in one of the directories on `PATH`.
pub fn on_path(name: &str) -> bool {
    let Some(path) = std::env::var_os("PATH") else {
        return false;
    };
    std::env::split_paths(&path).any(|dir| is_executable(&dir.join(name)))
}

/// A regular file with at least one execute bit (on Unix); a plain file
/// elsewhere. Without the bit, a same-named file earlier on PATH would hide
/// the real tool and make `spawn` fail instead of falling back.
#[cfg(unix)]
fn is_executable(path: &std::path::Path) -> bool {
    use std::os::unix::fs::PermissionsExt;
    std::fs::metadata(path)
        .map(|m| m.is_file() && m.permissions().mode() & 0o111 != 0)
        .unwrap_or(false)
}

#[cfg(not(unix))]
fn is_executable(path: &std::path::Path) -> bool {
    std::fs::metadata(path).map(|m| m.is_file()).unwrap_or(false)
}

/// How a backend is told to speak `text`: a program and its arguments (the
/// text itself is passed on stdin for the espeak tools, as an argument for
/// `spd-say`). Pure so tests can check the exact command line.
pub fn command_line(backend: Backend, text: &str) -> (&'static str, Vec<String>) {
    match backend {
        Backend::SpeechDispatcher => ("spd-say", vec!["-w".into(), "--".into(), text.into()]),
        Backend::EspeakNg | Backend::Espeak => (backend.program(), vec!["--stdin".into()]),
    }
}

/// Runs the speech tool; returns the child so `stop` can end it. The text is
/// written on a helper thread so `speak` never blocks the session loop.
fn spawn(backend: Backend, text: &str) -> std::io::Result<Child> {
    let (program, args) = command_line(backend, text);
    let mut cmd = Command::new(program);
    cmd.args(&args).stdout(Stdio::null()).stderr(Stdio::null());
    if backend == Backend::SpeechDispatcher {
        cmd.stdin(Stdio::null());
        cmd.spawn()
    } else {
        let mut child = cmd.stdin(Stdio::piped()).spawn()?;
        if let Some(mut stdin) = child.stdin.take() {
            let text = text.to_string();
            let _ = std::thread::Builder::new()
                .name("freefall-speech-input".into())
                .spawn(move || {
                    // The child reads to EOF; dropping stdin here closes it.
                    let _ = stdin.write_all(text.as_bytes());
                });
        }
        Ok(child)
    }
}

/// The real speech backend: whichever tool is on PATH.
pub struct LinuxSpeech {
    backend: Option<Backend>,
    child: Option<Child>,
}

impl LinuxSpeech {
    pub fn new(backend: Option<Backend>) -> Self {
        LinuxSpeech { backend, child: None }
    }

    pub fn detect() -> Self {
        LinuxSpeech::new(pick(on_path))
    }

    pub fn backend(&self) -> Option<Backend> {
        self.backend
    }

    fn reap(&mut self) {
        if let Some(mut child) = self.child.take() {
            if matches!(child.try_wait(), Ok(Some(_))) {
                return;
            }
            self.child = Some(child);
        }
    }
}

impl Speech for LinuxSpeech {
    fn speak(&mut self, text: &str) -> Result<(), String> {
        let Some(backend) = self.backend else {
            return Ok(());
        };
        if text.trim().is_empty() {
            return Ok(());
        }
        self.reap();
        // A new reply replaces the old one so two voices never overlap.
        self.stop();
        let child = spawn(backend, text).map_err(|err| format!("could not start {}: {err}", backend.program()))?;
        self.child = Some(child);
        Ok(())
    }

    fn stop(&mut self) {
        let was_speaking = self.child.is_some();
        if let Some(mut child) = self.child.take() {
            let _ = child.kill();
            let _ = child.wait();
        }
        if was_speaking && self.backend == Some(Backend::SpeechDispatcher) {
            // Kill the waiting child above, then clear anything queued.
            let _ = Command::new("spd-say")
                .arg("-S")
                .stdin(Stdio::null())
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .status();
        }
    }
}

impl Drop for LinuxSpeech {
    fn drop(&mut self) {
        self.stop();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn has(names: &'static [&'static str]) -> impl Fn(&str) -> bool {
        move |name| names.contains(&name)
    }

    #[test]
    fn speech_dispatcher_wins_then_espeak_ng_then_espeak() {
        assert_eq!(
            pick(has(&["espeak", "espeak-ng", "spd-say"])),
            Some(Backend::SpeechDispatcher)
        );
        assert_eq!(pick(has(&["espeak", "espeak-ng"])), Some(Backend::EspeakNg));
        assert_eq!(pick(has(&["espeak"])), Some(Backend::Espeak));
        assert_eq!(pick(has(&[])), None);
    }

    #[test]
    fn spd_say_gets_the_text_as_an_argument_with_wait_and_espeak_uses_stdin() {
        let (prog, args) = command_line(Backend::SpeechDispatcher, "-hello");
        assert_eq!(prog, "spd-say");
        assert_eq!(args, ["-w", "--", "-hello"]);
        for b in [Backend::EspeakNg, Backend::Espeak] {
            let (prog, args) = command_line(b, "hello");
            assert_eq!(prog, b.program());
            assert_eq!(args, ["--stdin"]);
        }
    }

    #[test]
    fn no_backend_means_silence_and_stop_is_safe() {
        let mut s = LinuxSpeech::new(None);
        assert!(s.speak("hello").is_ok());
        assert!(s.child.is_none());
        s.stop();
        assert!(s.child.is_none());
    }

    #[cfg(unix)]
    #[test]
    fn a_file_without_the_execute_bit_is_not_a_backend() {
        use std::os::unix::fs::PermissionsExt;

        let dir = std::env::temp_dir().join(format!("freefall-speech-test-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let tool = dir.join("espeak-ng");
        std::fs::write(&tool, "#!/bin/sh\n").unwrap();
        assert!(
            !is_executable(&tool),
            "a plain file earlier on PATH must not hide the real tool"
        );
        let mut perms = std::fs::metadata(&tool).unwrap().permissions();
        perms.set_mode(0o755);
        std::fs::set_permissions(&tool, perms).unwrap();
        assert!(is_executable(&tool));
        let _ = std::fs::remove_dir_all(&dir);
    }
}
