//! The safety gate's questions as desktop notifications with Allow and Deny.
//!
//! A `--stay` session types into other apps, so the question must not need
//! the terminal: clicking there would move the keyboard focus, and the text
//! being asked about would land in the terminal. `notify-send --wait` shows
//! the question and prints the button; only `allow` allows. Closing the
//! notification, no answer in time or no notification service means no.

use std::io::Read;
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant};

use freefall_client_core::protocol::ConfirmRequest;
use freefall_client_core::session::Confirmer;

/// The longest a question stays open, whatever the brain asks for.
const MAX_WAIT: Duration = Duration::from_secs(120);

struct Open {
    id: String,
    child: Child,
    until: Instant,
}

pub struct Notifications {
    program: String,
    open: Vec<Open>,
}

impl Default for Notifications {
    fn default() -> Self {
        Self::with_program("notify-send")
    }
}

impl Notifications {
    pub fn with_program(program: &str) -> Self {
        Notifications {
            program: program.into(),
            open: Vec::new(),
        }
    }
}

/// Notification bodies may be markup: show the brain's words as plain text.
fn plain(text: &str) -> String {
    text.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;")
}

impl Confirmer for Notifications {
    fn ask(&mut self, r: &ConfirmRequest) -> Result<(), String> {
        let child = Command::new(&self.program)
            .args(["--app-name=Freefall", "--urgency=critical", "--wait"])
            .args(["--action=allow=Allow", "--action=deny=Deny", "--"])
            .arg("Freefall asks before it acts")
            .arg(plain(&r.summary))
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .map_err(|e| format!("cannot show a notification with {}: {e}", self.program))?;
        let wait = Duration::try_from_secs_f64(r.countdown_s).unwrap_or(MAX_WAIT);
        self.open.push(Open {
            id: r.confirm_id.clone(),
            child,
            until: Instant::now() + wait.min(MAX_WAIT),
        });
        Ok(())
    }

    fn answers(&mut self) -> Vec<(String, bool)> {
        let mut answers = Vec::new();
        self.open.retain_mut(|q| {
            let approved = match q.child.try_wait() {
                Ok(None) if Instant::now() < q.until => return true,
                Ok(Some(status)) => {
                    let mut said = String::new();
                    if let Some(out) = q.child.stdout.as_mut() {
                        let _ = out.read_to_string(&mut said);
                    }
                    status.success() && said.trim() == "allow"
                }
                _ => {
                    close(&mut q.child);
                    false
                }
            };
            answers.push((q.id.clone(), approved));
            false
        });
        answers
    }
}

fn close(child: &mut Child) {
    let _ = child.kill();
    let _ = child.wait();
}

/// The session ended: a button pressed later answers nothing.
impl Drop for Notifications {
    fn drop(&mut self) {
        for q in &mut self.open {
            close(&mut q.child);
        }
    }
}

#[cfg(all(test, unix))]
mod tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;

    fn answer(name: &str, script: &str, countdown_s: f64) -> bool {
        let path = std::env::temp_dir().join(format!("freefall-confirm-{name}-{}", std::process::id()));
        std::fs::write(&path, format!("#!/bin/sh\n{script}\n")).unwrap();
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o755)).unwrap();
        let mut n = Notifications::with_program(path.to_str().unwrap());
        n.ask(&ConfirmRequest {
            confirm_id: "k_1".into(),
            cmd_id: None,
            summary: "type \"a b\"".into(),
            countdown_s,
        })
        .unwrap();
        let deadline = Instant::now() + Duration::from_secs(10);
        let answers = loop {
            let answers = n.answers();
            if !answers.is_empty() || Instant::now() > deadline {
                break answers;
            }
            std::thread::sleep(Duration::from_millis(10));
        };
        let _ = std::fs::remove_file(&path);
        assert_eq!(answers.len(), 1);
        assert_eq!(answers[0].0, "k_1");
        assert!(n.answers().is_empty(), "answered once");
        answers[0].1
    }

    #[test]
    fn only_the_allow_button_allows() {
        assert!(answer("allow", "echo allow", 10.0));
        assert!(!answer("deny", "echo deny", 10.0));
        assert!(!answer("closed", "exit 0", 10.0));
        assert!(!answer("failed", "echo allow; exit 1", 10.0));
        assert!(!answer("late", "exec sleep 30", 0.1));
    }

    #[test]
    fn no_notification_program_is_an_error_and_markup_is_text() {
        let mut n = Notifications::with_program("/nonexistent/notify-send");
        let r = ConfirmRequest {
            confirm_id: "k_1".into(),
            cmd_id: None,
            summary: String::new(),
            countdown_s: 1.0,
        };
        assert!(n.ask(&r).is_err());
        assert_eq!(plain("<b>&"), "&lt;b&gt;&amp;");
    }
}
