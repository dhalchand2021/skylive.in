//! The safety gate's questions as desktop notifications with Allow and Deny.
//!
//! A `--stay` session types into other apps, so the question must not need
//! the terminal: clicking there would move the keyboard focus, and the text
//! being asked about would land in the terminal. `notify-send --wait` shows
//! the question and prints the button; only `allow` allows. Closing the
//! notification, no answer in time or no notification service means no.
//!
//! A yes is for one window. Clicking a notification can bring another window
//! to the front, and an approved Return there could send a message. So the
//! question names the window in front, a yes brings that window back, and the
//! command is refused unless it is still in front when the input goes out.

use std::io::Read;
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant};

use freefall_client_core::protocol::ConfirmRequest;
use freefall_client_core::session::Confirmer;

/// The longest a question stays open, whatever the brain asks for.
const MAX_WAIT: Duration = Duration::from_secs(120);

/// The window that gets the keyboard.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Front {
    pub id: u32,
    pub title: String,
}

/// The desktop's windows, as far as a yes needs them.
pub trait Windows {
    /// The window with the keyboard now. None: no window, or it is unclear.
    fn front(&mut self) -> Option<u32>;
    /// The same once it stopped changing: a click just before the question may
    /// still be raising a window.
    fn settled_front(&mut self) -> Option<Front>;
    /// Give window `id` the keyboard again; whether it has it, and keeps it.
    fn bring_back(&mut self, id: u32) -> bool;
}

/// Said to the agent when the window of an approved command is gone or behind.
pub const WINDOW_CHANGED: &str = "bad_command: the window you approved this for is not in front any more";

struct Open {
    id: String,
    cmd_id: String,
    window: u32,
    child: Child,
    until: Instant,
}

pub struct Notifications {
    program: String,
    windows: Box<dyn Windows>,
    open: Vec<Open>,
    /// The approved command that has not run yet, and its window.
    approved: Option<(String, u32)>,
}

impl Notifications {
    pub fn new(windows: Box<dyn Windows>) -> Self {
        Self::with_program("notify-send", windows)
    }

    pub fn with_program(program: &str, windows: Box<dyn Windows>) -> Self {
        Notifications {
            program: program.into(),
            windows,
            open: Vec::new(),
            approved: None,
        }
    }
}

/// Notification bodies may be markup: show the brain's words as plain text.
fn plain(text: &str) -> String {
    text.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;")
}

impl Confirmer for Notifications {
    fn ask(&mut self, r: &ConfirmRequest) -> Result<(), String> {
        let cmd_id = r.cmd_id.clone().ok_or("cannot ask: the question names no command")?;
        let front = self
            .windows
            .settled_front()
            .ok_or("cannot ask: no window has the keyboard, so an answer would not say where it goes")?;
        let title: String = front.title.chars().take(80).collect();
        let child = Command::new(&self.program)
            .args(["--app-name=Freefall", "--urgency=critical", "--wait"])
            .args(["--action=allow=Allow", "--action=deny=Deny", "--"])
            .arg("Freefall asks before it acts")
            .arg(plain(&format!("{}\nIn window: {title}", r.summary)))
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .map_err(|e| format!("cannot show a notification with {}: {e}", self.program))?;
        let wait = Duration::try_from_secs_f64(r.countdown_s).unwrap_or(MAX_WAIT);
        self.open.push(Open {
            id: r.confirm_id.clone(),
            cmd_id,
            window: front.id,
            child,
            until: Instant::now() + wait.min(MAX_WAIT),
        });
        Ok(())
    }

    fn answers(&mut self) -> Vec<(String, bool)> {
        let mut answers = Vec::new();
        let (windows, allowed) = (&mut self.windows, &mut self.approved);
        self.open.retain_mut(|q| {
            let approved = match q.child.try_wait() {
                Ok(None) if Instant::now() < q.until => return true,
                Ok(Some(status)) => {
                    let mut said = String::new();
                    if let Some(out) = q.child.stdout.as_mut() {
                        let _ = out.read_to_string(&mut said);
                    }
                    let yes = status.success() && said.trim() == "allow" && windows.bring_back(q.window);
                    if yes {
                        *allowed = Some((q.cmd_id.clone(), q.window));
                    }
                    yes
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

    fn ready(&mut self, cmd_id: &str) -> Result<(), String> {
        match self.approved.take() {
            Some((id, window)) if id == cmd_id && self.windows.front() != Some(window) => Err(WINDOW_CHANGED.into()),
            _ => Ok(()),
        }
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

    /// Window 7 is in front; `back`: it can be brought back after a yes, and
    /// `after`: the window in front when the command runs.
    struct Fixed {
        back: bool,
        after: u32,
    }

    impl Windows for Fixed {
        fn front(&mut self) -> Option<u32> {
            Some(self.after)
        }
        fn settled_front(&mut self) -> Option<Front> {
            (self.after != 0).then(|| Front {
                id: 7,
                title: "Notes".into(),
            })
        }
        fn bring_back(&mut self, id: u32) -> bool {
            assert_eq!(id, 7);
            self.back
        }
    }

    const SAME: Fixed = Fixed { back: true, after: 7 };

    fn request() -> ConfirmRequest {
        ConfirmRequest {
            confirm_id: "k_1".into(),
            cmd_id: Some("c_1".into()),
            summary: "type \"a b\"".into(),
            countdown_s: 10.0,
        }
    }

    /// For every test that starts a program: started while another test still
    /// writes its script, it would inherit the open file, and Linux then
    /// refuses to run that script.
    fn one_at_a_time() -> std::sync::MutexGuard<'static, ()> {
        static ONE: std::sync::Mutex<()> = std::sync::Mutex::new(());
        ONE.lock().unwrap_or_else(|e| e.into_inner())
    }

    fn answer(name: &str, script: &str, countdown_s: f64) -> bool {
        run(name, script, countdown_s, SAME).0
    }

    /// The answer, and whether command c_1 may then post input.
    fn run(name: &str, script: &str, countdown_s: f64, windows: Fixed) -> (bool, Result<(), String>) {
        let _one = one_at_a_time();
        let path = std::env::temp_dir().join(format!("freefall-confirm-{name}-{}", std::process::id()));
        std::fs::write(&path, format!("#!/bin/sh\n{script}\n")).unwrap();
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o755)).unwrap();
        let mut n = Notifications::with_program(path.to_str().unwrap(), Box::new(windows));
        n.ask(&ConfirmRequest {
            countdown_s,
            ..request()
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
        (answers[0].1, n.ready("c_1"))
    }

    #[test]
    fn a_yes_holds_only_for_the_window_it_was_asked_for() {
        assert_eq!(run("same", "echo allow", 10.0, SAME), (true, Ok(())));
        let gone = Fixed { back: false, after: 9 };
        assert!(!run("gone", "echo allow", 10.0, gone).0, "the window did not come back");
        let moved = Fixed { back: true, after: 9 };
        assert_eq!(
            run("moved", "echo allow", 10.0, moved),
            (true, Err(WINDOW_CHANGED.into())),
            "another window came to the front after the yes"
        );
        let mut none = Notifications::new(Box::new(Fixed { back: true, after: 0 }));
        assert!(none.ask(&request()).is_err(), "no window: nothing to approve");
        assert_eq!(none.ready("c_1"), Ok(()), "commands that needed no yes are not held up");
    }

    #[test]
    fn the_question_names_the_window() {
        assert!(answer(
            "names",
            "for a; do last=$a; done; case $last in *'In window: Notes') echo allow;; esac",
            10.0
        ));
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
        let _one = one_at_a_time();
        let mut n = Notifications::with_program("/nonexistent/notify-send", Box::new(SAME));
        assert!(n.ask(&request()).is_err());
        assert_eq!(plain("<b>&"), "&lt;b&gt;&amp;");
    }
}
