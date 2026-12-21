//! History: the tasks of past runs, kept on this computer only (a JSON file,
//! owner-only, never sent anywhere). The unit is a task with its result lines
//! (the task book: what was planned, what ran, what failed).

use std::path::PathBuf;
use std::sync::{Arc, Mutex};

use serde::{Deserialize, Serialize};

use crate::bridge::{TaskInfo, TaskState};

const MAX_ENTRIES: usize = 200;
const MAX_LINES: usize = 200;

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Entry {
    /// Unique across runs: start time in ms plus the run's task id.
    pub uid: String,
    pub text: String,
    pub mode: String,
    pub app: Option<String>,
    /// "running", "done", "stopped" or "failed"
    pub state: String,
    pub started_ms: u64,
    pub lines: Vec<String>,
    pub error: Option<String>,
}

#[derive(Clone)]
pub struct History {
    path: Option<PathBuf>,
    entries: Arc<Mutex<Vec<Entry>>>,
    /// Task ids restart each run: this run's start makes uids unique.
    run_ms: u64,
}

fn now_ms() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_millis() as u64)
        .unwrap_or(0)
}

impl History {
    pub fn memory() -> Self {
        History {
            path: None,
            entries: Arc::default(),
            run_ms: now_ms(),
        }
    }

    pub fn open(dir: &std::path::Path) -> Self {
        let path = dir.join("history.json");
        let mut entries: Vec<Entry> = std::fs::read_to_string(&path)
            .ok()
            .and_then(|t| serde_json::from_str(&t).ok())
            .unwrap_or_default();
        // A task still "running" in the file never finished (the app was closed).
        for e in &mut entries {
            if e.state == "running" {
                e.state = "stopped".into();
            }
        }
        History {
            path: Some(path),
            entries: Arc::new(Mutex::new(entries)),
            run_ms: now_ms(),
        }
    }

    /// Record a task change. Saved when the task is no longer running.
    pub fn record(&self, t: &TaskInfo) {
        let state = match t.state {
            TaskState::Running => "running",
            TaskState::Done => "done",
            TaskState::Stopped => "stopped",
            TaskState::Failed => "failed",
        };
        let uid = format!("{}-{}", self.run_ms, t.id);
        let mut all = self.entries.lock().unwrap();
        let entry = Entry {
            uid: uid.clone(),
            text: t.text.clone(),
            mode: t.mode.to_string(),
            app: t.app.clone(),
            state: state.into(),
            started_ms: self.run_ms + t.id,
            lines: t.lines.iter().rev().take(MAX_LINES).rev().cloned().collect(),
            error: t.error.clone(),
        };
        match all.iter_mut().find(|e| e.uid == uid) {
            Some(e) => {
                *e = Entry {
                    started_ms: e.started_ms,
                    ..entry
                }
            }
            None => all.push(entry),
        }
        let excess = all.len().saturating_sub(MAX_ENTRIES);
        all.drain(..excess);
        if t.state != TaskState::Running
            && let Some(path) = &self.path
            && let Ok(bytes) = serde_json::to_vec(&*all)
        {
            let _ = crate::settings::write_private(path, &bytes);
        }
    }

    /// Newest first.
    pub fn list(&self) -> Vec<Entry> {
        let mut v = self.entries.lock().unwrap().clone();
        v.reverse();
        v
    }

    pub fn clear(&self) -> Result<(), String> {
        self.entries.lock().unwrap().clear();
        match &self.path {
            Some(p) => match std::fs::remove_file(p) {
                Ok(()) => Ok(()),
                Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(()),
                Err(e) => Err(e.to_string()),
            },
            None => Ok(()),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn task(id: u64, state: TaskState, lines: usize) -> TaskInfo {
        TaskInfo {
            id,
            text: format!("task {id}"),
            mode: "dry-run",
            app: None,
            state,
            lines: (0..lines).map(|i| format!("line {i}")).collect(),
            error: None,
        }
    }

    #[test]
    fn a_task_is_updated_in_place_and_listed_newest_first() {
        let h = History::memory();
        h.record(&task(1, TaskState::Running, 0));
        h.record(&task(1, TaskState::Done, 3));
        h.record(&task(2, TaskState::Failed, 1));
        let l = h.list();
        assert_eq!(l.len(), 2);
        assert_eq!((l[0].text.as_str(), l[0].state.as_str()), ("task 2", "failed"));
        assert_eq!((l[1].state.as_str(), l[1].lines.len()), ("done", 3));
    }

    #[test]
    fn it_is_capped() {
        let h = History::memory();
        for i in 0..(MAX_ENTRIES as u64 + 20) {
            h.record(&task(i, TaskState::Done, 0));
        }
        assert_eq!(h.list().len(), MAX_ENTRIES);
        h.record(&task(999, TaskState::Done, MAX_LINES + 50));
        assert_eq!(h.list()[0].lines.len(), MAX_LINES);
    }

    #[test]
    fn it_persists_finished_tasks_and_a_dead_running_one_becomes_stopped() {
        let d = std::env::temp_dir().join(format!("ff-history-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        let h = History::open(&d);
        h.record(&task(1, TaskState::Done, 2));
        h.record(&task(2, TaskState::Running, 0));
        h.record(&task(3, TaskState::Running, 0));
        h.record(&task(3, TaskState::Stopped, 0));
        let again = History::open(&d).list();
        assert_eq!(again.len(), 3);
        h.clear().unwrap();
        assert!(History::open(&d).list().is_empty());
        let _ = std::fs::remove_dir_all(&d);
    }
}
