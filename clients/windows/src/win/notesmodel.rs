//! The brain's `notes` command in the background: the setup page lists,
//! adds, removes and clears per-app notes through `freefall notes --json`.
//! The command runs the bundled brain's Python directly (no brain server
//! is needed), one at a time, and its last JSON line goes back to the page.

use std::cell::RefCell;
use std::io::Read;
use std::os::windows::process::CommandExt;
use std::path::Path;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

const CREATE_NO_WINDOW_FLAG: u32 = 0x0800_0000;
/// A notes command that hangs is stopped after this many seconds.
const TIMEOUT: Duration = Duration::from_secs(30);

struct Running {
    stdout: Arc<Mutex<Vec<u8>>>,
    child: Arc<Mutex<Option<Child>>>,
    cancelled: Arc<AtomicBool>,
    /// Set by the reader thread after the pipe ends: only then is the whole
    /// answer in `stdout` (the child may exit before the pipe is drained).
    done: Arc<AtomicBool>,
    started: Instant,
}

thread_local! {
    static RUNNING: RefCell<Option<Running>> = const { RefCell::new(None) };
}

/// True while a notes command is running.
pub fn running() -> bool {
    RUNNING.with(|r| r.borrow().is_some())
}

/// Start one `notes --json` command in the background. False when another
/// command is still running. A program that cannot start reports empty
/// output on the next poll (the page shows "did not answer").
pub fn start(program: &Path, args: &[String]) -> bool {
    if running() {
        return false;
    }
    let stdout = Arc::new(Mutex::new(Vec::new()));
    let child_slot: Arc<Mutex<Option<Child>>> = Arc::new(Mutex::new(None));
    let cancelled = Arc::new(AtomicBool::new(false));
    let done = Arc::new(AtomicBool::new(false));
    let mut command = Command::new(program);
    command
        .args(args)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .creation_flags(CREATE_NO_WINDOW_FLAG);
    if let Ok(mut child) = command.spawn() {
        let pipe = child.stdout.take();
        if let Ok(mut slot) = child_slot.lock() {
            *slot = Some(child);
        }
        let out_t = Arc::clone(&stdout);
        let child_t = Arc::clone(&child_slot);
        let cancelled_t = Arc::clone(&cancelled);
        let done_t = Arc::clone(&done);
        let spawned = thread::Builder::new().name("freefall-notes".into()).spawn(move || {
            if let Some(mut pipe) = pipe {
                let mut buf = vec![0u8; 8192];
                loop {
                    match pipe.read(&mut buf) {
                        Ok(0) | Err(_) => break,
                        Ok(n) => {
                            if let Ok(mut out) = out_t.lock() {
                                out.extend_from_slice(&buf[..n]);
                            }
                        }
                    }
                }
            }
            if !cancelled_t.load(Ordering::SeqCst)
                && let Ok(mut slot) = child_t.lock()
                && let Some(child) = slot.as_mut()
            {
                let _ = child.wait();
            }
            done_t.store(true, Ordering::SeqCst);
        });
        if spawned.is_err() {
            done.store(true, Ordering::SeqCst);
            if let Ok(mut slot) = child_slot.lock()
                && let Some(child) = slot.as_mut()
            {
                let _ = child.kill();
            }
        }
    } else {
        done.store(true, Ordering::SeqCst);
    }
    RUNNING.with(|r| {
        *r.borrow_mut() = Some(Running {
            stdout,
            child: child_slot,
            cancelled,
            done,
            started: Instant::now(),
        });
    });
    true
}

/// The command's output once it finished (its last JSON line is the
/// answer), or None while it still runs. A command past its time limit is
/// stopped and its partial output returned.
pub fn poll() -> Option<String> {
    RUNNING.with(|r| {
        let mut slot = r.borrow_mut();
        let running = slot.as_ref()?;
        let done = running.done.load(Ordering::SeqCst);
        let timed_out = running.started.elapsed() > TIMEOUT;
        if !done && !timed_out {
            return None;
        }
        if timed_out {
            running.cancelled.store(true, Ordering::SeqCst);
            if let Ok(mut c) = running.child.lock()
                && let Some(child) = c.as_mut()
            {
                let _ = child.kill();
                let _ = child.wait();
            }
        }
        let out = running
            .stdout
            .lock()
            .map(|b| String::from_utf8_lossy(&b).into_owned())
            .unwrap_or_default();
        *slot = None;
        Some(out)
    })
}

/// Stop a running notes command (the app is quitting or the page closed).
pub fn cancel() {
    RUNNING.with(|r| {
        if let Some(running) = r.borrow_mut().take() {
            running.cancelled.store(true, Ordering::SeqCst);
            if let Ok(mut c) = running.child.lock()
                && let Some(child) = c.as_mut()
            {
                let _ = child.kill();
                let _ = child.wait();
            }
        }
    });
}
