//! The brain child the tray app starts, and the per-user paths around it.
//!
//! The app stops only a child it started itself. A brain someone started by
//! hand keeps running; the tray only connects to it. The child's stdin is held
//! open for its lifetime and `FREEFALL_EXIT_WITH_APP=1` makes it exit when the
//! app goes away, even after a crash.

use std::fs::OpenOptions;
use std::os::windows::process::CommandExt;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};

use crate::tray::BrainCommand;

/// Per-user app data: settings, log, and the bundled brain's default data.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Paths {
    pub data_dir: PathBuf,
    pub settings: PathBuf,
    pub log: PathBuf,
}

pub fn paths() -> Paths {
    let base = std::env::var_os("LOCALAPPDATA")
        .map(PathBuf::from)
        .or_else(|| {
            std::env::var_os("USERPROFILE")
                .map(|home| PathBuf::from(home).join("AppData").join("Local"))
        })
        .unwrap_or_else(|| PathBuf::from("."));
    let data_dir = base.join("Freefall");
    Paths {
        settings: data_dir.join("settings.ini"),
        log: data_dir.join("brain.log"),
        data_dir,
    }
}

const CREATE_NO_WINDOW_FLAG: u32 = 0x0800_0000;

const KEY_ENVS: [&str; 11] = [
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "CLAUDE_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "OPENROUTER_API_KEY",
    "DEEPSEEK_API_KEY",
    "AI_GATEWAY_API_KEY",
    "OPENAI_COMPATIBLE_API_KEY",
    "DEEPGRAM_API_KEY",
    "TYPESAFE_API_KEY",
];

/// Start the bundled Python brain with a hidden console, its output in the
/// app's log, and stdin held by the caller. Demo gets no inherited provider
/// keys and no pointer lane, so its scripted model cannot reach the network.
pub fn spawn(cmd: &BrainCommand) -> Result<Child, String> {
    if let Some(dir) = cmd.log.parent() {
        std::fs::create_dir_all(dir).map_err(|e| format!("cannot create {}: {e}", dir.display()))?;
    }
    let log = OpenOptions::new()
        .create(true)
        .append(true)
        .open(&cmd.log)
        .map_err(|e| format!("cannot open {}: {e}", cmd.log.display()))?;
    let err = log
        .try_clone()
        .map_err(|e| format!("cannot open {} twice: {e}", cmd.log.display()))?;
    let mut p = Command::new(&cmd.program);
    p.args(&cmd.args)
        .stdin(Stdio::piped())
        .stdout(Stdio::from(log))
        .stderr(Stdio::from(err))
        .env("FREEFALL_EXIT_WITH_APP", "1");
    if let Some(dir) = cmd.log.parent() {
        p.current_dir(dir);
    }
    if !cmd.demo && !cmd.env.is_empty() {
        // Keys saved in the app reach only this child, in its environment
        // (never arguments, files or the log). The names go in
        // FREEFALL_APP_KEYS so the brain can say where its key came from.
        let mut names: Vec<&str> = Vec::new();
        for (name, value) in &cmd.env {
            p.env(name, value);
            names.push(name.as_str());
        }
        names.sort_unstable();
        p.env("FREEFALL_APP_KEYS", names.join(","));
    }
    if cmd.demo {
        for key in KEY_ENVS {
            p.env_remove(key);
        }
        p.env("FREEFALL_POINTER", "off");
        p.env("FREEFALL_LOG_SESSIONS", "0");
        for name in [
            "FREEFALL_DEXTER_URL",
            "FREEFALL_POINTER_GUARD_BOX",
            "FREEFALL_DEXTER_ALLOW_CLEARTEXT",
        ] {
            p.env_remove(name);
        }
        // Keep the scripted Demo's task store away from the user's real tasks.
        if let Some(dir) = cmd.log.parent() {
            p.env("FREEFALL_DATA_DIR", dir.join("demo-brain"));
        }
    }
    // No console window: the tray app is the only visible Freefall window.
    p.creation_flags(CREATE_NO_WINDOW_FLAG);
    p.spawn()
        .map_err(|e| format!("cannot start {}: {e}", cmd.program.display()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn paths_are_per_user_and_never_in_the_install_folder() {
        let p = paths();
        assert_eq!(p.settings.file_name().unwrap().to_string_lossy().to_string(), "settings.ini");
        assert_eq!(
            p.settings
                .parent()
                .unwrap()
                .file_name()
                .unwrap()
                .to_string_lossy()
                .to_string(),
            "Freefall"
        );
        assert_eq!(p.log.parent(), p.settings.parent());
        assert_eq!(p.data_dir.as_path(), p.settings.parent().unwrap());
    }
}
