//! Accessibility on a thread of its own. Reading another program's controls
//! waits for that program. When it hangs, the session must not hang with it:
//! Esc twice, a takeover and letting go of held keys all run there.
//!
//! The session waits for an answer only until the user wants control back or
//! [`LIMIT`] is over. What was given up can no longer act: see [`Permit`].

use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicU8, Ordering::SeqCst};
use std::sync::mpsc::{RecvTimeoutError, Sender, channel};
use std::time::{Duration, Instant};

use crate::backend::{Accessibility, AxAction, Focus};
use crate::privacy::{AxNode, TargetBinding};
use crate::protocol::AxElement;

/// One limit for every app; a setting, if big apps ever need more.
pub const LIMIT: Duration = Duration::from_secs(5);
const LOOK_EVERY: Duration = Duration::from_millis(10);

pub const INTERRUPTED: &str = "uia: interrupted by the user";
pub const NOT_ANSWERING: &str = "uia: the app is not responding, so its controls cannot be read";
const MAY_STILL: &str = "uia: the app did not answer in time and may still do this later; look before trying again";

/// How often the user stopped everything, and how often they took over, as
/// counted outside the session's thread.
pub type Signals = Box<dyn Fn() -> (u64, u64)>;

const OPEN: u8 = 0;
const TAKEN: u8 = 1;
const WITHDRAWN: u8 = 2;

/// Decides between "act" and "give up", so that only one of them happens. The
/// backend takes it right before it acts; after the session gave up it can't.
#[derive(Clone, Default)]
pub struct Permit(Arc<AtomicU8>);

impl Permit {
    pub fn take(&self) -> Result<(), String> {
        let r = self.0.compare_exchange(OPEN, TAKEN, SeqCst, SeqCst);
        r.map(|_| ()).map_err(|_| INTERRUPTED.into())
    }
    /// For long reads: nobody waits for this one any more.
    pub fn wanted(&self) -> Result<(), String> {
        (self.0.load(SeqCst) != WITHDRAWN)
            .then_some(())
            .ok_or(INTERRUPTED.into())
    }
    /// False: the action already went out.
    fn withdraw(&self) -> bool {
        self.0.compare_exchange(OPEN, WITHDRAWN, SeqCst, SeqCst).is_ok()
    }
}

type Job = Box<dyn FnOnce(&mut dyn Accessibility) + Send>;

pub struct OffThread {
    jobs: Sender<Job>,
    permit: Permit,
    /// A call is running, perhaps one that was given up.
    running: Arc<AtomicBool>,
    since: Instant,
    limit: Duration,
    signals: Signals,
    mark: (u64, u64),
    takeover: bool,
}

impl OffThread {
    /// `make` runs on the new thread, which then owns the backend.
    pub fn start<A: Accessibility>(
        limit: Duration,
        signals: Signals,
        make: impl FnOnce(Permit) -> Result<A, String> + Send + 'static,
    ) -> Result<OffThread, String> {
        let (jobs, todo) = channel::<Job>();
        let (tx, ready) = channel();
        let permit = Permit::default();
        let theirs = permit.clone();
        std::thread::Builder::new()
            .name("freefall-accessibility".into())
            .spawn(move || {
                let mut ax = match make(theirs) {
                    Ok(ax) => ax,
                    Err(e) => return drop(tx.send(Err(e))),
                };
                let _ = tx.send(Ok(()));
                for job in todo {
                    job(&mut ax);
                }
            })
            .map_err(|e| format!("uia: {e}"))?;
        ready.recv().map_err(|_| "uia: its thread ended")??;
        Ok(OffThread {
            jobs,
            permit,
            running: Arc::default(),
            since: Instant::now(),
            limit,
            mark: signals(),
            signals,
            takeover: false,
        })
    }

    fn interrupted(&self) -> bool {
        let now = (self.signals)();
        now.0 != self.mark.0 || (self.takeover && now.1 != self.mark.1)
    }

    fn give_up(&self) -> Option<&'static str> {
        if self.interrupted() {
            return Some(INTERRUPTED);
        }
        (self.since.elapsed() > self.limit).then_some(NOT_ANSWERING)
    }

    fn call<R: Send + 'static>(
        &mut self,
        f: impl FnOnce(&mut dyn Accessibility) -> Result<R, String> + Send + 'static,
    ) -> Result<R, String> {
        // One that was given up may still hang. Its time counts from its start,
        // so a dead app costs the limit once, not on every call.
        while self.running.load(SeqCst) {
            if let Some(why) = self.give_up() {
                return Err(why.into());
            }
            std::thread::sleep(LOOK_EVERY);
        }
        // The user may have stopped while an earlier read of this round ran.
        if self.interrupted() {
            return Err(INTERRUPTED.into());
        }
        self.permit.0.store(OPEN, SeqCst);
        self.running.store(true, SeqCst);
        self.since = Instant::now();
        let (tx, answer) = channel();
        let running = self.running.clone();
        let job: Job = Box::new(move |ax| {
            struct RunningGuard(Arc<AtomicBool>);
            impl Drop for RunningGuard {
                fn drop(&mut self) {
                    self.0.store(false, SeqCst);
                }
            }
            let guard = RunningGuard(running);
            let r = f(ax);
            // Clear `running` BEFORE waking the caller so back-to-back calls
            // never hit a spurious LOOK_EVERY sleep; on panic, Drop clears it.
            drop(guard);
            let _ = tx.send(r);
        });
        if self.jobs.send(job).is_err() {
            self.running.store(false, SeqCst);
            return Err("uia: its thread ended".into());
        }
        loop {
            match answer.recv_timeout(LOOK_EVERY) {
                Ok(r) => return r,
                Err(RecvTimeoutError::Disconnected) => return Err("uia: its thread ended".into()),
                Err(RecvTimeoutError::Timeout) => {
                    if let Some(why) = self.give_up() {
                        return Err(if self.permit.withdraw() { why } else { MAY_STILL }.into());
                    }
                }
            }
        }
    }
}

impl Drop for OffThread {
    fn drop(&mut self) {
        self.permit.withdraw();
    }
}

impl Accessibility for OffThread {
    fn watch(&mut self, takeover: bool) {
        self.mark = (self.signals)();
        self.takeover = takeover;
    }
    fn tree(&mut self, target: TargetBinding, region: [f64; 4], frame: [u32; 2]) -> Result<Vec<AxNode>, String> {
        self.call(move |ax| ax.tree(target, region, frame))
    }
    fn act(&mut self, target: TargetBinding, element: &AxElement, action: &AxAction) -> Result<&'static str, String> {
        let (element, action) = (element.clone(), action.clone());
        self.call(move |ax| ax.act(target, &element, &action))
    }
    fn focus(&mut self, target: TargetBinding) -> Option<Focus> {
        self.call(move |ax| Ok(ax.focus(target))).ok().flatten()
    }
    fn secure_fields(&mut self, target: Option<TargetBinding>) -> Result<Vec<[f64; 4]>, String> {
        self.call(move |ax| ax.secure_fields(target))
    }
}
