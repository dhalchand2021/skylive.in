//! Per-app notes: instructions the model follows in one app only.
//!
//! The brain keeps them (`freefall notes`, src/freefall/app_notes.py); the
//! setup page lists, adds and removes them through that command with
//! `--json`. This module only reads the answer, builds the arguments and
//! names the running apps the page offers. Nothing here sends a request or
//! stores a note itself.

use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};

/// What `notes --json` prints: the outcome, the app name the notes are
/// stored under, every app's notes, and whether notes are sent at all.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct Answer {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub error: Option<String>,
    #[serde(default)]
    pub app: Option<String>,
    #[serde(default)]
    pub apps: BTreeMap<String, Vec<String>>,
    #[serde(default)]
    pub enabled: bool,
}

impl Default for Answer {
    fn default() -> Self {
        Answer {
            ok: true,
            error: None,
            app: None,
            apps: BTreeMap::new(),
            enabled: true,
        }
    }
}

impl Answer {
    pub fn failed(message: &str) -> Answer {
        Answer {
            ok: false,
            error: Some(message.to_string()),
            app: None,
            apps: BTreeMap::new(),
            enabled: false,
        }
    }

    /// App names in the order the page shows them.
    pub fn app_names(&self) -> Vec<String> {
        let mut names: Vec<String> = self.apps.keys().cloned().collect();
        names.sort_by(|a, b| a.to_lowercase().cmp(&b.to_lowercase()).then(a.cmp(b)));
        names
    }
}

/// The last JSON object of the tool's output (anything printed before it,
/// such as a warning, is skipped), or None.
pub fn parse(output: &str) -> Option<Answer> {
    let line = output.lines().rev().find(|l| l.trim_start().starts_with('{'))?;
    serde_json::from_str(line.trim()).ok()
}

/// `["-B", "-m", "freefall.cli", "notes", "--json", ...]`; `--` ends the
/// options so an app name or note that starts with `-` is still read as the
/// app or the note.
pub fn args(action: &str, app: Option<&str>, note: Option<&str>, config: Option<&str>) -> Vec<String> {
    let mut out = vec![
        "-B".into(),
        "-m".into(),
        "freefall.cli".into(),
        "notes".into(),
        "--json".into(),
    ];
    if let Some(c) = config.filter(|c| !c.is_empty()) {
        out.push("--config".into());
        out.push(c.to_string());
    }
    match action {
        "add" => {
            out.push("add".into());
            out.push("--".into());
            out.push(app.unwrap_or("").to_string());
            out.push(note.unwrap_or("").to_string());
        }
        "remove" => {
            out.push("remove".into());
            out.push("--".into());
            out.push(app.unwrap_or("").to_string());
        }
        "clear" => out.push("clear".into()),
        _ => out.push("list".into()),
    }
    out
}

/// How names are compared here: case and a trailing `.exe` do not matter.
fn key_name(name: &str) -> String {
    let k = name.trim().to_ascii_lowercase();
    k.strip_suffix(".exe").unwrap_or(&k).trim().to_string()
}

/// The running apps the page offers: executable names, Freefall itself
/// left out, each name once (case-insensitive), sorted.
pub fn choices(running: Vec<String>, own: &str) -> Vec<String> {
    let own_key = key_name(own);
    let mut out: Vec<(String, String)> = Vec::new();
    for name in running {
        let trimmed = name.trim().to_string();
        let key = key_name(&trimmed);
        if key.is_empty() || key == own_key || out.iter().any(|(k, _)| *k == key) {
            continue;
        }
        out.push((key, trimmed));
    }
    out.sort_by(|a, b| a.0.cmp(&b.0));
    out.into_iter().map(|(_, name)| name).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_the_brains_answer_and_skips_warnings() {
        let out = "warning: ignoring something\n{\"ok\": true, \"error\": null, \"app\": \"Mail\", \"apps\": {\"Safari\": [\"Use private windows\"], \"Mail\": [\"Signe Sam\"]}, \"enabled\": true}\n";
        let a = parse(out).unwrap();
        assert!(a.ok && a.error.is_none() && a.app.as_deref() == Some("Mail") && a.enabled);
        assert_eq!(a.app_names(), ["Mail", "Safari"]);
        assert_eq!(a.apps["Mail"], ["Signe Sam"]);
        let refused: Answer = serde_json::from_str(
            r#"{"ok": false, "error": "a note is at most 200 characters", "app": null, "apps": {}, "enabled": false}"#,
        )
        .unwrap();
        assert!(!refused.ok && !refused.enabled);
        assert_eq!(refused.error.as_deref(), Some("a note is at most 200 characters"));
        assert!(parse("Traceback (most recent call last):\n").is_none());
        assert!(parse("").is_none());
    }

    #[test]
    fn builds_the_brain_notes_command_with_an_option_terminator() {
        assert_eq!(
            args("list", None, None, None),
            ["-B", "-m", "freefall.cli", "notes", "--json", "list"]
        );
        assert_eq!(
            args("add", Some("--config=/tmp/x"), Some("-h"), None),
            [
                "-B",
                "-m",
                "freefall.cli",
                "notes",
                "--json",
                "add",
                "--",
                "--config=/tmp/x",
                "-h"
            ]
        );
        assert_eq!(
            args("remove", Some("-v"), None, None),
            ["-B", "-m", "freefall.cli", "notes", "--json", "remove", "--", "-v"]
        );
        assert_eq!(args("clear", None, None, Some("C:\\cfg.toml")).last().unwrap(), "clear");
        assert!(args("list", None, None, Some("C:\\cfg.toml")).contains(&"C:\\cfg.toml".to_string()));
    }

    #[test]
    fn offers_running_apps_once_without_freefall_itself() {
        let running = vec![
            "notepad".to_string(),
            "Freefall-tray".to_string(),
            "Notepad".to_string(),
            "explorer".to_string(),
            " ".to_string(),
        ];
        assert_eq!(choices(running, "freefall-tray"), ["explorer", "notepad"]);
        assert!(choices(Vec::new(), "freefall-tray").is_empty());
        assert_eq!(
            choices(vec!["A.exe".into(), "a".into(), "b".into()], "x"),
            ["A.exe", "b"]
        );
    }
}
