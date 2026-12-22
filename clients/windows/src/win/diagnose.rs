//! The brain's setup check in the background: `freefall setup --json` asks
//! each agent CLI its own status (its categories only), looks for a trusted
//! `cloudflared` and checks the tunnel address and token. Nothing is sent
//! and no key value comes back: the answer is one JSON object of names and
//! categories, posted to the page by the tray thread.
//!
//! One check runs at a time. Its child gets the tunnel token (when one is
//! saved) in its environment, never in arguments or a file.

use std::cell::RefCell;
use std::os::windows::process::CommandExt;
use std::path::Path;
use std::process::{Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::Instant;

const CREATE_NO_WINDOW_FLAG: u32 = 0x0800_0000;
/// How long the page may wait before it is told the check took too long.
const TIMEOUT_S: f32 = 25.0;

struct Running {
    /// What the page asked about (its own selection key, echoed back).
    key: String,
    slot: Arc<Mutex<Option<Result<String, String>>>>,
    started: Instant,
}

thread_local! {
    static RUNNING: RefCell<Option<Running>> = const { RefCell::new(None) };
}

/// Start one check in the background. False when a check is still running
/// (the page asks again when the answer arrives).
pub fn start(program: &Path, args: &[String], env: &[(String, String)], key: &str) -> bool {
    if RUNNING.with(|r| r.borrow().is_some()) {
        return false;
    }
    let slot: Arc<Mutex<Option<Result<String, String>>>> = Arc::new(Mutex::new(None));
    RUNNING.with(|r| {
        *r.borrow_mut() = Some(Running {
            key: key.to_string(),
            slot: Arc::clone(&slot),
            started: Instant::now(),
        });
    });
    let program = program.to_path_buf();
    let args: Vec<String> = args.to_vec();
    let env: Vec<(String, String)> = env.to_vec();
    let spawned = std::thread::Builder::new()
        .name("freefall-setup-check".into())
        .spawn(move || {
            let mut p = Command::new(&program);
            p.args(&args)
                .stdin(Stdio::null())
                .stdout(Stdio::piped())
                .stderr(Stdio::null());
            for (name, value) in &env {
                p.env(name, value);
            }
            p.creation_flags(CREATE_NO_WINDOW_FLAG);
            let result = match p.output() {
                Ok(out) if out.status.success() => {
                    let text = String::from_utf8_lossy(&out.stdout).trim().to_string();
                    if serde_json::from_str::<serde_json::Value>(&text).is_ok() {
                        Ok(text)
                    } else {
                        Err("The brain's setup answer could not be read.".to_string())
                    }
                }
                Ok(_) => Err("The brain's setup check failed.".to_string()),
                Err(e) => Err(format!("The brain's setup check could not run: {e}")),
            };
            if let Ok(mut slot) = slot.lock() {
                *slot = Some(result);
            }
        });
    if spawned.is_err() {
        RUNNING.with(|r| {
            *r.borrow_mut() = None;
        });
        return false;
    }
    true
}

/// The finished answer (its key, then the JSON report or why it failed),
/// once. None while it is still running; after `TIMEOUT_S` the check is
/// given up and a new one may start (the old child exits by itself).
pub fn take() -> Option<(String, Result<String, String>)> {
    let finished = RUNNING.with(|r| {
        let borrowed = r.borrow();
        let run = borrowed.as_ref()?;
        let done = run.slot.lock().ok().and_then(|slot| slot.as_ref().cloned());
        let timed_out = run.started.elapsed().as_secs_f32() > TIMEOUT_S;
        if done.is_none() && !timed_out {
            return None;
        }
        let result = done.unwrap_or_else(|| Err("The brain's setup check took too long.".to_string()));
        Some((run.key.clone(), result))
    });
    if finished.is_some() {
        RUNNING.with(|r| {
            *r.borrow_mut() = None;
        });
    }
    finished
}
