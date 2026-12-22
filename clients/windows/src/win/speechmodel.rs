//! The brain's `speech-model` command in the background: check, download
//! and remove the on-device speech models. Each stdout line comes back to
//! the tray thread as it arrives (the state machine lives in
//! `freefall_client_core::voice::SpeechModels`); one command runs at a
//! time, and cancel kills it. The command runs the bundled brain's Python
//! directly, so it works during setup before any brain server exists.

use std::cell::RefCell;
use std::io::Read;
use std::os::windows::process::CommandExt;
use std::path::Path;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;

use freefall_client_core::voice::SpeechJob;

const CREATE_NO_WINDOW_FLAG: u32 = 0x0800_0000;

struct Update {
    lines: Vec<String>,
    done: Option<bool>,
}

struct Running {
    job: SpeechJob,
    shared: Arc<Mutex<Update>>,
    child: Arc<Mutex<Option<Child>>>,
    cancelled: Arc<AtomicBool>,
}

thread_local! {
    static RUNNING: RefCell<Option<Running>> = const { RefCell::new(None) };
}

/// True while a speech-model command is running.
pub fn running() -> bool {
    RUNNING.with(|r| r.borrow().is_some())
}

/// Start one command in the background. False when another command is
/// still running. A program that cannot start reports a failed end on the
/// next poll (never an error on the tray thread).
pub fn start(job: SpeechJob, program: &Path, args: &[String]) -> bool {
    if running() {
        return false;
    }
    let shared = Arc::new(Mutex::new(Update {
        lines: Vec::new(),
        done: None,
    }));
    let child_slot: Arc<Mutex<Option<Child>>> = Arc::new(Mutex::new(None));
    let cancelled = Arc::new(AtomicBool::new(false));
    let mut command = Command::new(program);
    command
        .args(args)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .creation_flags(CREATE_NO_WINDOW_FLAG);
    match command.spawn() {
        Ok(mut child) => {
            let stdout = child.stdout.take();
            if let Ok(mut slot) = child_slot.lock() {
                *slot = Some(child);
            }
            let shared_t = Arc::clone(&shared);
            let child_t = Arc::clone(&child_slot);
            let cancelled_t = Arc::clone(&cancelled);
            let spawned = thread::Builder::new()
                .name("freefall-speech-model".into())
                .spawn(move || {
                    if let Some(stdout) = stdout {
                        let mut reader = stdout;
                        let mut buf = vec![0u8; 4096];
                        let mut pending: Vec<u8> = Vec::new();
                        loop {
                            match reader.read(&mut buf) {
                                Ok(0) | Err(_) => break,
                                Ok(n) => {
                                    pending.extend_from_slice(&buf[..n]);
                                    while let Some(pos) = pending.iter().position(|&b| b == b'\n') {
                                        let line = pending.drain(..=pos).collect::<Vec<u8>>();
                                        let text = String::from_utf8_lossy(&line[..line.len() - 1])
                                            .trim_end_matches('\r')
                                            .to_string();
                                        if let Ok(mut u) = shared_t.lock() {
                                            u.lines.push(text);
                                        }
                                    }
                                }
                            }
                        }
                        // A last line without its newline is still a line.
                        if !pending.is_empty() {
                            let text = String::from_utf8_lossy(&pending).trim().to_string();
                            if !text.is_empty()
                                && let Ok(mut u) = shared_t.lock()
                            {
                                u.lines.push(text);
                            }
                        }
                    }
                    let ok = match child_t.lock() {
                        Ok(mut slot) => match slot.as_mut() {
                            Some(child) => child.wait().map(|s| s.success()).unwrap_or(false),
                            None => false,
                        },
                        Err(_) => false,
                    };
                    if !cancelled_t.load(Ordering::SeqCst)
                        && let Ok(mut u) = shared_t.lock()
                    {
                        u.done = Some(ok);
                    }
                });
            if spawned.is_err() {
                if let Ok(mut u) = shared.lock() {
                    u.done = Some(false);
                }
            }
        }
        Err(_) => {
            let mut u = match shared.lock() {
                Ok(u) => u,
                Err(_) => return false,
            };
            u.done = Some(false);
        }
    }
    RUNNING.with(|r| {
        *r.borrow_mut() = Some(Running {
            job,
            shared,
            child: child_slot,
            cancelled,
        });
    });
    true
}

/// New lines and, once, whether the command exited with success. When the
/// command ends the slot is cleared and a new one may start.
pub fn poll() -> Option<(SpeechJob, Vec<String>, Option<bool>)> {
    let update = RUNNING.with(|r| {
        let borrowed = r.borrow();
        let run = borrowed.as_ref()?;
        let mut u = run.shared.lock().ok()?;
        let lines = std::mem::take(&mut u.lines);
        let done = u.done;
        if lines.is_empty() && done.is_none() {
            return None;
        }
        Some((run.job.clone(), lines, done))
    });
    if matches!(&update, Some((_, _, Some(_)))) {
        RUNNING.with(|r| {
            *r.borrow_mut() = None;
        });
    }
    update
}

/// Kill the command in flight (Cancel, or a stop that ends the download):
/// nothing half-downloaded counts. A killed download's `.part` file is
/// replaced on the next download and removed with the model.
pub fn cancel() {
    let run = RUNNING.with(|r| r.borrow_mut().take());
    if let Some(run) = run {
        run.cancelled.store(true, Ordering::SeqCst);
        if let Ok(mut slot) = run.child.lock()
            && let Some(child) = slot.as_mut()
        {
            let _ = child.kill();
        }
    }
}
