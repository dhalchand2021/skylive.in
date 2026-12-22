//! The brain process this app starts (loopback WebSocket, owner token).
//!
//! The app always starts its own brain with a fresh 32-byte owner token:
//! only the app that started the brain counts as the user's settings for
//! Drive consent, confirmations and Live. Keys saved in the Credential
//! Manager go to this child process only, as environment variables (never in
//! arguments, files or the WebSocket). An inherited `*_API_KEY` from the
//! environment is not passed on, as in the macOS app.
//!
//! Development: `FREEFALL_PYTHON` picks the interpreter, else the bundled
//! `brain/python/python.exe` in an install, else the repo's `.venv` next to
//! the executable. `FREEFALL_BRAIN_URL` connects to an already running brain
//! instead (unverified; tests and development).

use std::net::SocketAddr;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::Duration;

use freefall_client_core::owner::{self, Place};
use freefall_client_core::protocol::DEFAULT_BRAIN_URL;
use freefall_client_core::transport::loopback_addr;
use freefall_windows::brain::{START_WAIT, StartedBrain};

use crate::settings::{KEY_ACCOUNTS, Settings, load_key};

/// How long one probe of a brain port may take.
const PROBE_WAIT: Duration = Duration::from_secs(1);

pub struct BrainHandle {
    started: Option<StartedBrain>,
    pub url: String,
    /// The token the brain must prove; None when this app did not start it.
    pub owner_token: Option<String>,
    pub notes: Vec<String>,
}

impl BrainHandle {
    /// Connect to `FREEFALL_BRAIN_URL` if set, else find the Python and start
    /// the brain on the asked loopback port or the next free one (like the
    /// Windows client's `ensure`).
    pub fn start(settings: &Settings, exe: &Path) -> Result<BrainHandle, String> {
        if let Ok(url) = std::env::var("FREEFALL_BRAIN_URL")
            && !url.trim().is_empty()
        {
            let token = owner::from_env(url.trim());
            return Ok(BrainHandle {
                started: None,
                url: url.trim().to_string(),
                owner_token: token,
                notes: Vec::new(),
            });
        }
        let python = find_python(exe).ok_or_else(|| {
            "No Python brain found. Set FREEFALL_PYTHON to a Python with Freefall installed \
             (for a source checkout: .venv\\Scripts\\python.exe), or install the Freefall package."
                .to_string()
        })?;
        let asked = loopback_addr(DEFAULT_BRAIN_URL)?;
        let place = owner::place(asked, &|a| owner::listener(a, PROBE_WAIT))?;
        let (addr, token, moved) = match place {
            // A Freefall brain someone else started: use it, unverified.
            Place::Use(addr) => {
                let url = owner::url(addr);
                return Ok(BrainHandle {
                    started: None,
                    url,
                    owner_token: None,
                    notes: vec![
                        "A Freefall brain already runs on this PC; Drive and Live need the brain this app starts. \
                         Close the other brain and restart Freefall to give it full control."
                            .into(),
                    ],
                });
            }
            Place::Start { addr, moved } => (addr, owner::random_hex()?, moved),
        };
        let mut notes = Vec::new();
        if let Some(note) = moved {
            notes.push(note);
        }
        let cmd = command(&python, addr, &token, settings);
        let started = StartedBrain::start(cmd, addr, START_WAIT)?;
        let url = owner::url(addr);
        Ok(BrainHandle {
            started: Some(started),
            url,
            owner_token: Some(token),
            notes,
        })
    }

    /// The brain's `note:` lines so far (missing key, local checker, voice off).
    pub fn refresh_notes(&mut self) -> Vec<String> {
        if let Some(b) = &self.started {
            let observed = b.notes();
            for n in observed {
                if !self.notes.contains(&n) {
                    self.notes.push(n);
                }
            }
        }
        self.notes.clone()
    }

    /// When the brain exited during the run: why, with its own output.
    pub fn exited(&mut self) -> Option<String> {
        self.started.as_mut().and_then(|b| b.exited())
    }
}

impl Drop for BrainHandle {
    fn drop(&mut self) {
        // StartedBrain stops the brain and collects its output on drop.
        self.started.take();
    }
}

/// The Python interpreter for the brain:
/// 1. `FREEFALL_PYTHON` (development, tests),
/// 2. the bundled `brain\python\python.exe` one folder above an installed
///    `bin\freefall.exe` (the MSI layout),
/// 3. `.venv\Scripts\python.exe` in this checkout (walking up from the exe
///    and from the current folder), for `cargo run`.
pub fn find_python(exe: &Path) -> Option<PathBuf> {
    if let Some(p) = std::env::var_os("FREEFALL_PYTHON").filter(|v| !v.is_empty()) {
        let p = PathBuf::from(p);
        if p.is_file() {
            return Some(p);
        }
    }
    if let Some(p) = freefall_windows::brain::bundled_python(exe) {
        return Some(p);
    }
    let mut starts: Vec<PathBuf> = Vec::new();
    if let Some(dir) = exe.parent() {
        starts.push(dir.to_path_buf());
    }
    if let Ok(cwd) = std::env::current_dir() {
        starts.push(cwd);
    }
    for start in starts {
        let mut dir = Some(start.as_path());
        for _ in 0..10 {
            let Some(d) = dir else { break };
            let venv = d.join(".venv").join("Scripts").join("python.exe");
            if venv.is_file() {
                return Some(venv);
            }
            dir = d.parent();
        }
    }
    None
}

/// The brain command: isolated Python (`-I -B -u`), loopback only, named
/// hosted services only (`--only-named-hosted`), the app's model and voice
/// settings, the owner token and the keys saved in the Credential Manager.
pub fn command(python: &Path, addr: SocketAddr, token: &str, settings: &Settings) -> Command {
    let mut cmd = Command::new(python);
    cmd.args(["-I", "-B", "-u", "-m", "freefall.cli", "serve", "--host"])
        .arg(addr.ip().to_string())
        .arg("--port")
        .arg(addr.port().to_string())
        .arg("--only-named-hosted")
        .arg("--decider")
        .arg("local");
    for arg in settings.brain_args() {
        cmd.arg(arg);
    }
    // Inherited API keys never reach the brain: only the keys stored in the
    // app's Credential Manager (and its provider choice) are named.
    let mut inherited_keys = Vec::new();
    for (k, _) in std::env::vars_os() {
        if let Some(name) = k.to_str() {
            let upper = name.to_uppercase();
            if upper.ends_with("_API_KEY") || KEY_ACCOUNTS.contains(&upper.as_str()) {
                inherited_keys.push(name.to_string());
            }
        }
    }
    for k in inherited_keys {
        cmd.env_remove(k);
    }
    cmd.env_remove(owner::TOKEN_ENV);
    let mut given = Vec::new();
    for env in settings.key_envs() {
        if let Some(secret) = load_key(env)
            && !secret.is_empty()
        {
            cmd.env(env, &secret);
            given.push(env);
        }
    }
    cmd.env("FREEFALL_APP_KEYS", given.join(","));
    cmd.env("FREEFALL_EXIT_WITH_APP", "1");
    cmd.env("PYTHONUNBUFFERED", "1");
    cmd.env(owner::TOKEN_ENV, token);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        // No console window for the brain: it logs to our pipes only.
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    cmd.stdin(std::process::Stdio::piped())
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::piped());
    cmd
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_command_names_the_model_voice_and_owner_token() {
        let s = Settings {
            provider: "openai".into(),
            model: "gpt-6-luna".into(),
            stt: "openai:gpt-4o-mini-transcribe".into(),
            ..Settings::default()
        };
        let addr: SocketAddr = "127.0.0.1:8765".parse().unwrap();
        let cmd = command(Path::new("python.exe"), addr, &"a".repeat(64), &s);
        let args: Vec<String> = cmd.get_args().map(|a| a.to_string_lossy().into_owned()).collect();
        let joined = args.join(" ");
        assert!(joined.contains("-I -B -u -m freefall.cli serve --host 127.0.0.1 --port 8765 --only-named-hosted"));
        assert!(joined.contains("--app-provider openai:gpt-6-luna"));
        assert!(joined.contains("--stt openai:gpt-4o-mini-transcribe"));
        let envs: Vec<(String, Option<String>)> = cmd
            .get_envs()
            .map(|(k, v)| {
                (
                    k.to_string_lossy().into_owned(),
                    v.map(|v| v.to_string_lossy().into_owned()),
                )
            })
            .collect();
        assert!(
            envs.iter()
                .any(|(k, v)| k == "FREEFALL_OWNER_TOKEN" && v.as_deref() == Some(&"a".repeat(64)))
        );
        assert!(
            envs.iter()
                .any(|(k, v)| k == "FREEFALL_EXIT_WITH_APP" && v.as_deref() == Some("1"))
        );
    }
}
