//! A [`Speech`] backend that runs a speaker program as a child process
//! (#161). `speak` kills the previous child first — a new line replaces the
//! old one — and `stop` kills it. Used by the Linux client
//! (speech-dispatcher's `spd-say`, `espeak-ng` or `espeak`) and the Windows
//! client (System.Speech through PowerShell). All I/O is detached and every
//! error is swallowed: speech never fails a task.

use std::process::{Child, Command, Stdio};

use crate::backend::Speech;

/// One speaker program. `args` builds the command line for one line of text.
pub struct ProcSpeech {
    program: &'static str,
    args: fn(&str) -> Vec<String>,
    child: Option<Child>,
}

impl ProcSpeech {
    pub fn new(program: &'static str, args: fn(&str) -> Vec<String>) -> Self {
        ProcSpeech {
            program,
            args,
            child: None,
        }
    }

    fn kill(&mut self) {
        if let Some(mut c) = self.child.take() {
            let _ = c.kill();
            let _ = c.wait(); // no zombie
        }
    }
}

impl Speech for ProcSpeech {
    fn speak(&mut self, text: &str) {
        self.kill();
        self.child = Command::new(self.program)
            .args((self.args)(text))
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()
            .ok();
    }

    fn stop(&mut self) {
        self.kill();
    }
}

impl Drop for ProcSpeech {
    fn drop(&mut self) {
        self.kill();
    }
}

/// The first of `programs` found on PATH, if any. `which` without the dep:
/// checks every PATH entry for an executable file of that name.
pub fn on_path(programs: &[&'static str]) -> Option<&'static str> {
    let path = std::env::var_os("PATH")?;
    for dir in std::env::split_paths(&path) {
        for p in programs {
            #[cfg(unix)]
            {
                use std::os::unix::fs::PermissionsExt;
                if dir
                    .join(p)
                    .metadata()
                    .is_ok_and(|m| m.is_file() && m.permissions().mode() & 0o111 != 0)
                {
                    return Some(p);
                }
            }
            #[cfg(windows)]
            {
                for ext in ["exe", "bat", "cmd", ""] {
                    if dir.join(format!("{p}{ext}")).is_file() {
                        return Some(p);
                    }
                }
            }
            #[cfg(not(any(unix, windows)))]
            if dir.join(p).is_file() {
                return Some(p);
            }
        }
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn on_path_finds_a_real_tool_and_misses_a_fake_one() {
        assert_eq!(on_path(&["sh"]), Some("sh"));
        assert_eq!(on_path(&["no-such-freefall-speaker"]), None);
    }

    #[test]
    fn proc_speech_swallows_a_missing_program() {
        let mut s = ProcSpeech::new("no-such-freefall-speaker", |t| vec![t.into()]);
        s.speak("hello"); // spawn fails silently
        s.stop();
        s.speak("again");
    }

    #[test]
    fn proc_speech_runs_a_real_program_and_stops_it() {
        if on_path(&["sleep"]).is_none() {
            return;
        }
        let mut s = ProcSpeech::new("sleep", |_| vec!["30".into()]);
        s.speak(""); // sleeps 30s in the child
        assert!(s.child.is_some());
        s.stop(); // killed at once, not after 30s
        assert!(s.child.is_none());
    }
}
