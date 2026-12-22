//! Task history and the local task memory: OS-neutral and tested on any OS.
//!
//! Every task the brain announces gets one record (a fresh id, start time and
//! mode, even when an older run had the same task id: the brain numbers tasks
//! from 1 in every session). Each finished command becomes a step with its
//! six clocks, sent by the brain as `clock.report`. History is kept in
//! `%LOCALAPPDATA%\Freefall\history.json` (cap 200 tasks), inspectable in
//! the History window: replay in dry-run, copy the log.
//!
//! Memory is the user's recent tasks and stated preferences, kept on this PC
//! in `~/.freefall/memory.json` (the same path as the macOS app). It is
//! opt-in (set in Set up…), viewable and clearable there, and only a short
//! summary (`memory.set`, capped at 1500 characters) goes with a request to
//! the planner; nothing else leaves the PC. Only tasks the user started in
//! the app are remembered, never a task the model added, an MCP client's,
//! a History replay, a Live-delegated task or Demo's scripted run.

use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{SystemTime, UNIX_EPOCH};

use serde::{Deserialize, Serialize};

use freefall_client_core::lines::{self, Line};
use freefall_client_core::protocol::{ClockReport, TaskUpdated};

pub const HISTORY_LIMIT: usize = 200;
pub const MAX_NOTES: usize = 10;
pub const MAX_MEMORY_TASKS: usize = 12;
pub const MAX_MEMORY_PREFERENCES: usize = 12;
pub const MAX_MEMORY_ENTRY_CHARS: usize = 200;
pub const MAX_MEMORY_CONTEXT_CHARS: usize = 1500;

/// The user's local memory: recent tasks and stated preferences, newest
/// first, as short lines the planner gets as context.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct MemoryEntry {
    pub text: String,
    #[serde(default)]
    pub at: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct MemoryContents {
    #[serde(default = "memory_version")]
    pub version: u32,
    #[serde(default)]
    pub tasks: Vec<MemoryEntry>,
    #[serde(default)]
    pub preferences: Vec<MemoryEntry>,
}

fn memory_version() -> u32 {
    1
}

impl Default for MemoryContents {
    fn default() -> Self {
        MemoryContents {
            version: memory_version(),
            tasks: Vec::new(),
            preferences: Vec::new(),
        }
    }
}

impl MemoryContents {
    pub fn is_empty(&self) -> bool {
        self.tasks.is_empty() && self.preferences.is_empty()
    }
}

/// Unix time in milliseconds (the timestamps history and memory store).
pub fn now_ms() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis() as f64)
        .unwrap_or(0.0)
}

/// `%LOCALAPPDATA%\Freefall\history.json` (never in the install folder).
pub fn default_history_path() -> PathBuf {
    let base = std::env::var_os("LOCALAPPDATA")
        .map(PathBuf::from)
        .or_else(|| std::env::var_os("USERPROFILE").map(|home| PathBuf::from(home).join("AppData").join("Local")))
        .unwrap_or_else(|| PathBuf::from("."));
    base.join("Freefall").join("history.json")
}

/// `~/.freefall/memory.json`, the same place the macOS app keeps it.
pub fn default_memory_path() -> PathBuf {
    let home = std::env::var_os("USERPROFILE")
        .or_else(|| std::env::var_os("HOME"))
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("."));
    home.join(".freefall").join("memory.json")
}

fn atomic_write(path: &Path, bytes: &[u8]) -> Result<(), String> {
    if let Some(dir) = path.parent() {
        std::fs::create_dir_all(dir).map_err(|e| format!("cannot create {}: {e}", dir.display()))?;
    }
    let name = path
        .file_name()
        .map(|n| n.to_string_lossy().into_owned())
        .unwrap_or_else(|| "file".into());
    let tmp = path.with_file_name(format!(".{name}.{}.tmp", std::process::id()));
    std::fs::write(&tmp, bytes).map_err(|e| format!("cannot write {}: {e}", tmp.display()))?;
    if let Err(e) = std::fs::rename(&tmp, path) {
        let _ = std::fs::remove_file(&tmp);
        return Err(format!("cannot replace {}: {e}", path.display()));
    }
    Ok(())
}

// ------------------------------------------------------------- task history

/// One executed command line with its six clocks (ms), for the Ask window's
/// active steps, Recent and the History window.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct Step {
    pub id: String,
    pub line: String,
    /// Plain words: `Typed "Jev"`, `Clicked`.
    pub text: String,
    /// done | active | waiting | todo | failed.
    pub status: String,
    #[serde(default = "yes")]
    pub ok: bool,
    #[serde(default)]
    pub via: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub see: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub send: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub think: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub act: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub app: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub check: Option<f64>,
    /// The confirmation wait inside Act.
    #[serde(default, rename = "waitedMs", skip_serializing_if = "Option::is_none")]
    pub waited_ms: Option<f64>,
}

fn yes() -> bool {
    true
}

impl Step {
    pub fn new(id: &str, line: &str, ok: bool, via: &str) -> Step {
        Step {
            id: id.to_string(),
            line: line.to_string(),
            text: words(line),
            status: if ok { "done" } else { "failed" }.into(),
            ok,
            via: via.to_string(),
            see: None,
            send: None,
            think: None,
            act: None,
            app: None,
            check: None,
            waited_ms: None,
        }
    }

    /// All six clocks added up (ms): fewer when some were not measured.
    pub fn total_ms(&self) -> f64 {
        [self.see, self.send, self.think, self.act, self.app, self.check]
            .into_iter()
            .flatten()
            .sum()
    }
}

/// Plain words for a command line (`click 712 116` -> `Clicked`).
pub fn words(line: &str) -> String {
    let Ok(parsed) = lines::parse(line) else {
        return line.to_string();
    };
    match parsed {
        Line::Type { text } => format!("Typed \"{text}\""),
        Line::Click { .. } => "Clicked".into(),
        Line::Double { .. } => "Double-clicked".into(),
        Line::Press { keys } => format!("Pressed {}", keys.join("+")),
        Line::Scroll { .. } => "Scrolled".into(),
        Line::Drag { .. } => "Dragged".into(),
        Line::Move { .. } => "Moved".into(),
        Line::Wait { ms } => format!("Waited {ms} ms"),
        Line::PressElement { .. } => "Pressed".into(),
        Line::TypeElement { text, .. } => format!("Typed \"{text}\""),
        Line::FocusElement { .. } => "Focused".into(),
        Line::Open { target } => format!("Opened {target}"),
        Line::Point { label, .. } | Line::PointElement { label, .. } => match label {
            Some(l) if !l.is_empty() => format!("Pointed at \"{l}\""),
            _ => "Pointed".into(),
        },
        Line::Draw(_) => "Drew".into(),
        Line::ClearInk => "Cleared the drawings".into(),
        Line::Copy { .. } => "Copied the picture".into(),
        Line::Hold { key } => format!("Held {key}"),
        Line::Release { key } => format!("Released {key}"),
        Line::NoInput { verb } => {
            let rest = line.trim().strip_prefix(verb.as_str()).unwrap_or("").trim();
            let text = unquote(rest);
            match verb.as_str() {
                "say" => format!("Said \"{text}\""),
                "done" => {
                    if text.is_empty() {
                        "Done".into()
                    } else {
                        text
                    }
                }
                "note" => "Noted".into(),
                "task" => "Updated the task list".into(),
                "inspect" => "Looked closer".into(),
                "point" => "Pointed".into(),
                _ => line.to_string(),
            }
        }
    }
}

/// The text inside one quoted string (`"Jev"` -> `Jev`), escapes undone;
/// anything else is returned trimmed.
fn unquote(text: &str) -> String {
    let t = text.trim();
    if !(t.starts_with('"') && t.ends_with('"') && t.len() >= 2) {
        return t.to_string();
    }
    let inner = &t[1..t.len() - 1];
    let mut out = String::new();
    let mut chars = inner.chars();
    while let Some(c) = chars.next() {
        if c == '\\' {
            match chars.next() {
                Some('n') => out.push('\n'),
                Some('t') => out.push('\t'),
                Some(c @ ('"' | '\'' | '\\')) => out.push(c),
                Some(c) => {
                    out.push('\\');
                    out.push(c);
                }
                None => out.push('\\'),
            }
        } else {
            out.push(c);
        }
    }
    out
}

/// One task from the brain's first update to its end, with its steps.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct TaskRecord {
    pub id: String,
    /// `<brain session>/<task id>`: the brain numbers tasks from 1 in every
    /// session, so the raw task id is not unique. None in an older record.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub run: Option<String>,
    pub title: String,
    /// active | queued | done | stopped.
    pub state: String,
    /// Start and end, in milliseconds since the Unix epoch.
    pub started: f64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub ended: Option<f64>,
    pub mode: String,
    #[serde(default)]
    pub notes: Vec<String>,
    #[serde(default)]
    pub steps: Vec<Step>,
}

impl TaskRecord {
    pub fn duration_ms(&self, now: f64) -> f64 {
        (self.ended.unwrap_or(now) - self.started).max(0.0)
    }
    pub fn landed(&self) -> bool {
        self.state == "done"
    }
}

static SERIAL: AtomicU64 = AtomicU64::new(0);

fn new_id(now: f64) -> String {
    let n = SERIAL.fetch_add(1, Ordering::Relaxed);
    format!("{:x}-{:x}", now as u64, n)
}

/// History bookkeeping: brain events land on the record of their own run.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct TaskBook {
    pub tasks: Vec<TaskRecord>,
}

impl TaskBook {
    /// `<session>/<task id>`: commands and task ids belong to one brain run.
    pub fn run(session: Option<&str>, task: &str) -> String {
        format!("{}/{}", session.unwrap_or(""), task)
    }

    /// Applies a task update; a task first seen gets a new record (fresh id,
    /// start time and mode) even when an older run had the same task id.
    /// Returns the record index and whether it was new.
    pub fn update(&mut self, t: &TaskUpdated, session: Option<&str>, mode: &str, now: f64) -> (usize, bool) {
        let key = Self::run(session, &t.id_string());
        if let Some(i) = self.tasks.iter().position(|r| r.run.as_deref() == Some(key.as_str())) {
            let r = &mut self.tasks[i];
            r.state = t.state.clone();
            r.title = t.title.clone();
            if let Some(n) = &t.notes {
                r.notes = n.iter().take(MAX_NOTES).cloned().collect();
            }
            if matches!(t.state.as_str(), "done" | "stopped") && r.ended.is_none() {
                r.ended = Some(now);
            }
            return (i, false);
        }
        let ended = matches!(t.state.as_str(), "done" | "stopped").then_some(now);
        self.tasks.insert(
            0,
            TaskRecord {
                id: new_id(now),
                run: Some(key),
                title: t.title.clone(),
                state: t.state.clone(),
                started: now,
                ended,
                mode: mode.to_string(),
                notes: t
                    .notes
                    .as_ref()
                    .map(|n| n.iter().take(MAX_NOTES).cloned().collect())
                    .unwrap_or_default(),
                steps: Vec::new(),
            },
        );
        if self.tasks.len() > HISTORY_LIMIT {
            self.tasks.truncate(HISTORY_LIMIT);
        }
        (0, true)
    }

    /// The active task of this session (never a stale record from history).
    pub fn active_index(&self, session: Option<&str>) -> Option<usize> {
        let prefix = Self::run(session, "");
        self.tasks
            .iter()
            .position(|r| r.state == "active" && r.run.as_deref().is_some_and(|k| k.starts_with(&prefix)))
    }

    /// Records a finished command as a step of the active task, matching
    /// command ids within that record only.
    pub fn record(&mut self, step: Step, session: Option<&str>) -> bool {
        let Some(i) = self.active_index(session) else {
            return false;
        };
        let steps = &mut self.tasks[i].steps;
        if let Some(j) = steps.iter().position(|s| s.id == step.id) {
            steps[j] = step;
        } else {
            steps.push(step);
        }
        true
    }

    /// The step a clock report belongs to: command ids restart with each
    /// brain session, so only this session's records are searched.
    pub fn step_index(&self, cmd: &str, session: Option<&str>) -> Option<(usize, usize)> {
        let prefix = Self::run(session, "");
        for (i, t) in self.tasks.iter().enumerate() {
            if t.run.as_deref().is_some_and(|k| k.starts_with(&prefix))
                && let Some(j) = t.steps.iter().position(|s| s.id == cmd)
            {
                return Some((i, j));
            }
        }
        None
    }

    pub fn clock(&mut self, c: &ClockReport, session: Option<&str>) -> bool {
        let Some((i, j)) = self.step_index(&c.cmd_id, session) else {
            return false;
        };
        let s = &mut self.tasks[i].steps[j];
        s.see = c.obs;
        s.send = c.net;
        s.think = c.inf;
        s.act = c.disp;
        s.app = c.app;
        s.check = c.fb;
        true
    }

    /// The task the Ask window shows as Now: the active one, if any.
    pub fn current(&self) -> Option<&TaskRecord> {
        self.tasks.iter().find(|t| t.state == "active")
    }

    /// The latest finished tasks (at most 3), newest first, for Recent.
    pub fn recent(&self) -> Vec<&TaskRecord> {
        self.tasks.iter().filter(|t| t.state != "active").take(3).collect()
    }

    /// Load `history.json`; a missing or broken file means no history.
    pub fn load(path: &Path) -> TaskBook {
        let Ok(text) = std::fs::read_to_string(path) else {
            return TaskBook::default();
        };
        let mut tasks: Vec<TaskRecord> = serde_json::from_str(&text).unwrap_or_default();
        if tasks.len() > HISTORY_LIMIT {
            tasks.truncate(HISTORY_LIMIT);
        }
        TaskBook { tasks }
    }

    /// Save the newest 200 tasks atomically (best effort: history is local).
    pub fn save(&self, path: &Path) {
        let tasks: Vec<&TaskRecord> = self.tasks.iter().take(HISTORY_LIMIT).collect();
        if let Ok(text) = serde_json::to_vec(&tasks) {
            let _ = atomic_write(path, &text);
        }
    }
}

// ------------------------------------------------------------------- memory

/// Whether a task update goes into memory: only tasks the user started in
/// the app (typed, spoken or re-activated), when they become active, with
/// memory on and outside Demo's scripted run. A task the model added
/// (`task add "Always ..."`) never becomes a stored task or preference.
pub fn remembers(t: &TaskUpdated, memory_on: bool, first_run: bool) -> bool {
    memory_on && !first_run && t.started_by_user() && t.state == "active"
}

/// One line, capped, with anything that looks like a key or password dropped.
pub fn clean_memory_text(text: &str) -> Option<String> {
    let lower = text.to_lowercase();
    if ["password", "passcode", "api key", "secret", "token"]
        .iter()
        .any(|w| lower.contains(w))
    {
        return None;
    }
    let words: Vec<&str> = text.split_whitespace().filter(|w| !looks_secret(w)).collect();
    let line = words.join(" ");
    if line.is_empty() {
        return None;
    }
    Some(line.chars().take(MAX_MEMORY_ENTRY_CHARS).collect())
}

fn looks_secret(word: &str) -> bool {
    let core = word.trim_matches(|c: char| !c.is_alphanumeric() && !matches!(c, '-' | '_' | '.' | '/' | '+' | '='));
    if core.chars().count() < 20 {
        return false;
    }
    let allowed = |c: char| c.is_alphanumeric() || matches!(c, '-' | '_' | '.' | '/' | '+' | '=');
    core.chars().all(allowed) && core.chars().any(|c| c.is_ascii_digit()) && core.chars().any(|c| c.is_alphabetic())
}

/// "Remember that I use Arc", "I prefer dark mode", "always reply in French".
pub fn stated_preference(text: &str) -> Option<String> {
    let t = text.trim();
    let lower = t.to_lowercase();
    for p in ["remember that ", "remember: ", "remember "] {
        if lower.starts_with(p) {
            return Some(t[p.len()..].to_string());
        }
    }
    for p in [
        "i prefer ",
        "i always ",
        "i never ",
        "i like ",
        "i use ",
        "call me ",
        "always ",
        "never ",
        "my name is ",
    ] {
        if lower.starts_with(p) {
            return Some(t.to_string());
        }
    }
    None
}

/// The user's local memory store (`~/.freefall/memory.json`).
#[derive(Debug, Clone, PartialEq)]
pub struct MemoryStore {
    pub path: PathBuf,
    pub contents: MemoryContents,
}

impl MemoryStore {
    pub fn new(path: PathBuf) -> MemoryStore {
        let mut s = MemoryStore {
            path,
            contents: MemoryContents::default(),
        };
        s.reload();
        s
    }

    pub fn reload(&mut self) {
        self.contents = match std::fs::read_to_string(&self.path) {
            Ok(text) => serde_json::from_str(&text).unwrap_or_default(),
            Err(_) => MemoryContents::default(),
        };
    }

    /// Record a task the user asked for, plus the preference it states, if
    /// any. Returns whether anything was stored.
    pub fn record(&mut self, task: &str, now: f64) -> bool {
        let Some(t) = clean_memory_text(task) else {
            return false;
        };
        self.contents.tasks.retain(|e| !e.text.eq_ignore_ascii_case(&t));
        self.contents.tasks.insert(0, MemoryEntry { text: t, at: now });
        self.contents.tasks.truncate(MAX_MEMORY_TASKS);
        if let Some(p) = stated_preference(task).and_then(|p| clean_memory_text(&p)) {
            self.contents.preferences.retain(|e| !e.text.eq_ignore_ascii_case(&p));
            self.contents.preferences.insert(0, MemoryEntry { text: p, at: now });
            self.contents.preferences.truncate(MAX_MEMORY_PREFERENCES);
        }
        let _ = self.save();
        true
    }

    /// Clear every remembered task and preference (and the file).
    pub fn clear(&mut self) {
        self.contents = MemoryContents::default();
        let _ = std::fs::remove_file(&self.path);
    }

    /// Write the memory atomically in the user's profile folder.
    pub fn save(&self) -> Result<(), String> {
        let text = serde_json::to_vec_pretty(&self.contents).map_err(|e| e.to_string())?;
        atomic_write(&self.path, &text)
    }

    /// The short planner context ("" when empty, capped at 1500 characters).
    pub fn context(&self) -> String {
        context(&self.contents)
    }
}

/// The planner context for these contents: preferences first, then recent
/// tasks (newest first), capped at 1500 Unicode scalars (as Python counts).
pub fn context(c: &MemoryContents) -> String {
    if c.is_empty() {
        return String::new();
    }
    let mut lines: Vec<String> = Vec::new();
    if !c.preferences.is_empty() {
        lines.push(format!(
            "Stated preferences: {}",
            c.preferences
                .iter()
                .map(|e| e.text.as_str())
                .collect::<Vec<_>>()
                .join(" | ")
        ));
    }
    if !c.tasks.is_empty() {
        lines.push(format!(
            "Recent tasks (newest first): {}",
            c.tasks.iter().map(|e| e.text.as_str()).collect::<Vec<_>>().join(" | ")
        ));
    }
    lines.join("\n").chars().take(MAX_MEMORY_CONTEXT_CHARS).collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn update(id: &str, state: &str, title: &str, origin: Option<&str>) -> TaskUpdated {
        TaskUpdated {
            task_id: json!(id),
            state: state.into(),
            title: title.into(),
            notes: None,
            origin: origin.map(str::to_string),
        }
    }

    #[test]
    fn a_restarted_brain_starts_a_new_record_for_the_same_task_id() {
        let mut book = TaskBook::default();
        let first = 1_000_000.0;
        book.update(
            &update("1", "active", "open Google Chrome", Some("user")),
            Some("s_a"),
            "background",
            first,
        );
        book.record(
            Step::new("c_000000000001", "press cmd+space", true, "pid-events"),
            Some("s_a"),
        );
        book.update(
            &TaskUpdated {
                notes: Some(vec!["Opened Chrome".into()]),
                ..update("1", "done", "open Google Chrome", Some("user"))
            },
            Some("s_a"),
            "background",
            first + 5_000.0,
        );
        // The brain restarts: task "1" and command c_000000000001 again.
        let second = 2_000_000.0;
        book.update(
            &update("1", "active", "search YouTube", Some("user")),
            Some("s_b"),
            "drive",
            second,
        );
        book.record(Step::new("c_000000000001", "click 10 10", true, "posted"), Some("s_b"));
        book.update(
            &update("1", "done", "search YouTube", Some("user")),
            Some("s_b"),
            "drive",
            second + 3_000.0,
        );

        assert_eq!(book.tasks.len(), 2);
        let new = &book.tasks[0];
        let old = &book.tasks[1];
        assert_ne!(new.id, old.id);
        assert_eq!(
            (new.title.as_str(), new.mode.as_str(), new.started),
            ("search YouTube", "drive", second)
        );
        assert_eq!(new.ended, Some(second + 3_000.0));
        assert_eq!(
            new.steps.iter().map(|s| s.line.as_str()).collect::<Vec<_>>(),
            ["click 10 10"]
        );
        assert_eq!(
            (old.title.as_str(), old.mode.as_str(), old.started),
            ("open Google Chrome", "background", first)
        );
        assert_eq!(old.ended, Some(first + 5_000.0));
        assert_eq!(old.notes, ["Opened Chrome"]);
        assert_eq!(
            old.steps.iter().map(|s| s.line.as_str()).collect::<Vec<_>>(),
            ["press cmd+space"]
        );
    }

    #[test]
    fn steps_and_clocks_ignore_stale_records_from_history() {
        let mut book = TaskBook {
            tasks: vec![TaskRecord {
                id: "1".into(),
                run: None,
                title: "old".into(),
                state: "active".into(),
                started: 0.0,
                ended: None,
                mode: "background".into(),
                notes: Vec::new(),
                steps: vec![Step::new("c_000000000001", "press cmd+space", true, "posted")],
            }],
        };
        assert!(!book.record(Step::new("c_000000000001", "type x", true, "posted"), Some("s_b")));
        assert_eq!(book.tasks[0].steps.len(), 1);
        assert_eq!(book.step_index("c_000000000001", Some("s_b")), None);

        book.update(&update("1", "active", "new", None), Some("s_b"), "drive", 5_000.0);
        assert!(book.record(Step::new("c_000000000001", "type x", true, "posted"), Some("s_b")));
        assert_eq!(book.tasks.len(), 2);
        assert_eq!(
            book.tasks[0].steps.iter().map(|s| s.line.as_str()).collect::<Vec<_>>(),
            ["type x"]
        );
        assert_eq!(book.tasks[1].steps.len(), 1);
        assert_eq!(book.step_index("c_000000000001", Some("s_b")), Some((0, 0)));
    }

    #[test]
    fn clocks_land_on_their_step_and_the_six_sum_up() {
        let mut book = TaskBook::default();
        book.update(
            &update("1", "active", "search", Some("user")),
            Some("s_a"),
            "background",
            1.0,
        );
        book.record(Step::new("c1", "click 10 20", true, "posted"), Some("s_a"));
        assert!(book.clock(
            &ClockReport {
                cmd_id: "c1".into(),
                obs: Some(12.5),
                net: Some(1.0),
                inf: Some(300.0),
                line: Some(20.0),
                disp: Some(3.0),
                app: Some(4.0),
                fb: Some(5.0),
            },
            Some("s_a"),
        ));
        let s = &book.tasks[0].steps[0];
        assert_eq!(
            (s.see, s.send, s.think, s.act, s.app, s.check),
            (Some(12.5), Some(1.0), Some(300.0), Some(3.0), Some(4.0), Some(5.0))
        );
        assert_eq!(s.total_ms(), 325.5);
        // Another session's command id never matches this one's step.
        assert!(!book.clock(
            &ClockReport {
                cmd_id: "c1".into(),
                obs: None,
                net: None,
                inf: None,
                line: None,
                disp: None,
                app: None,
                fb: None,
            },
            Some("s_b"),
        ));
        // Missing clocks are None, never zero.
        assert!(book.clock(
            &ClockReport {
                cmd_id: "c1".into(),
                obs: None,
                net: None,
                inf: None,
                line: None,
                disp: None,
                app: None,
                fb: None,
            },
            Some("s_a"),
        ));
        assert_eq!((book.tasks[0].steps[0].see, book.tasks[0].steps[0].app), (None, None));
    }

    #[test]
    fn history_round_trips_and_drops_the_oldest_over_the_cap() {
        let root = std::env::temp_dir().join(format!("freefall-history-{}", std::process::id()));
        let path = root.join("history.json");
        let mut book = TaskBook::default();
        for i in 0..(HISTORY_LIMIT + 5) {
            book.update(
                &update(&format!("{i}"), "done", &format!("task {i}"), None),
                Some("s"),
                "dry-run",
                i as f64,
            );
        }
        assert_eq!(book.tasks.len(), HISTORY_LIMIT);
        book.save(&path);
        let loaded = TaskBook::load(&path);
        assert_eq!(loaded.tasks.len(), HISTORY_LIMIT);
        assert_eq!(loaded.tasks[0].title, format!("task {}", HISTORY_LIMIT + 4));
        // A broken file means no history, never a failed app start.
        std::fs::write(&path, b"{not json").unwrap();
        assert!(TaskBook::load(&path).tasks.is_empty());
        let _ = std::fs::remove_dir_all(root);
    }

    #[test]
    fn words_describe_the_command_for_steps_and_history() {
        assert_eq!(words("type \"Jev\""), "Typed \"Jev\"");
        assert_eq!(words("click 712 116"), "Clicked");
        assert_eq!(words("press cmd+space"), "Pressed cmd+space");
        assert_eq!(words("wait 250"), "Waited 250 ms");
        assert_eq!(words(r#"say "All done.""#), "Said \"All done.\"");
        assert_eq!(words("done \"Checked the results\""), "Checked the results");
        assert_eq!(words("open \"Notepad\""), "Opened Notepad");
        assert_eq!(words("copy 10 20 300 200"), "Copied the picture");
        assert_eq!(words("unknown line"), "unknown line");
    }

    #[test]
    fn memory_keeps_only_user_tasks_with_memory_on_and_outside_demo() {
        assert!(remembers(&update("1", "active", "t", Some("user")), true, false));
        assert!(!remembers(&update("1", "active", "t", Some("user")), false, false));
        assert!(!remembers(&update("1", "active", "t", Some("user")), true, true));
        assert!(!remembers(&update("1", "done", "t", Some("user")), true, false));
        assert!(!remembers(&update("1", "active", "t", Some("model")), true, false));
        assert!(!remembers(&update("1", "active", "t", None), true, false));
    }

    #[test]
    fn memory_records_tasks_and_preferences_newest_first_and_caps_them() {
        let root = std::env::temp_dir().join(format!("freefall-memory-{}", std::process::id()));
        let path = root.join("memory.json");
        let mut store = MemoryStore::new(path.clone());
        assert_eq!(store.context(), "");
        assert!(store.record("open the browser", 1.0));
        assert!(store.record("I prefer dark mode", 2.0));
        assert_eq!(store.contents.tasks[0].text, "I prefer dark mode");
        assert_eq!(store.contents.preferences[0].text, "I prefer dark mode");
        // The same task does not repeat.
        assert!(store.record("I prefer dark mode", 3.0));
        assert_eq!(
            store
                .contents
                .tasks
                .iter()
                .filter(|e| e.text == "I prefer dark mode")
                .count(),
            1
        );
        let text = store.context();
        assert!(text.starts_with("Stated preferences: I prefer dark mode"), "{text}");
        assert!(text.contains("Recent tasks (newest first):"), "{text}");
        // Saved for the next launch.
        let loaded = MemoryStore::new(path.clone());
        assert_eq!(loaded.contents, store.contents);
        // A key or password and a secret-looking word are dropped, and a
        // task that mentions one is never stored.
        assert!(!store.record("save my password to the app", 4.0));
        assert!(!store.record("my api key", 5.0));
        assert!(store.record("use sk-1234567890abcdefghijklmnop now", 6.0));
        assert!(store.contents.tasks[0].text.contains("now"));
        assert!(!store.contents.tasks[0].text.contains("sk-1234567890abcdefghijklmnop"));
        // Caps: 12 tasks, 12 preferences, 200 characters per entry.
        for i in 0..20 {
            store.record(&format!("always task {i}"), 20.0 + i as f64);
        }
        assert_eq!(store.contents.tasks.len(), MAX_MEMORY_TASKS);
        assert_eq!(store.contents.preferences.len(), MAX_MEMORY_PREFERENCES);
        let long = "a".repeat(300);
        assert!(store.record(&long, 50.0));
        assert_eq!(store.contents.tasks[0].text.chars().count(), MAX_MEMORY_ENTRY_CHARS);
        assert!(store.context().chars().count() <= MAX_MEMORY_CONTEXT_CHARS);
        store.clear();
        assert!(store.contents.is_empty());
        assert!(!path.exists());
        let _ = std::fs::remove_dir_all(root);
    }

    #[test]
    fn older_history_files_without_run_still_load() {
        let text = r#"[{"id":"2","title":"open Google Chrome","state":"done","started":700000000,"ended":700000010,"mode":"background","notes":[],"steps":[{"id":"c_000000000001","line":"press cmd+space","text":"Pressed cmd+space","status":"done","ok":true,"via":"pid-events"}]}]"#;
        let tasks: Vec<TaskRecord> = serde_json::from_str(text).unwrap();
        assert_eq!(tasks.len(), 1);
        assert_eq!((tasks[0].id.as_str(), tasks[0].run.as_deref()), ("2", None));
        assert_eq!(tasks[0].steps.len(), 1);
    }
}
