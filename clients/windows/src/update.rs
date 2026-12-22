//! Built-in updates, the app's half (design: src/freefall/update.py): the
//! opt-in check, the two prompts, the signed MSI and the rollback. The
//! network, the signed manifest and the SHA-256 live in the brain
//! (`freefall/update.py`): the app runs it as
//! `python -I -m freefall.cli update check|download --json` and reads one
//! JSON object. Everything here is pure and unit tested on any OS; the
//! Win32 side (WinTrust, msiexec, the registry) is in `win::update`.
//!
//! Nothing here runs on its own. The app (or "Check for Updates…") calls it
//! only after the user asked, or when the opt-in daily check is on.
//!
//! What makes an update trusted on Windows: the signed manifest and the
//! MSI's SHA-256 (checked by the brain), and then the MSI's Authenticode
//! signature. A running build that is signed accepts only an installer
//! signed by the same publisher, named by the manifest too; an unsigned
//! build relies on the signed manifest plus the SHA-256 and says so. No
//! update key shipped in this build: no verified updates (`no_key`).

use std::path::Path;

/// This build's version (MAJOR.MINOR.PATCH): the fallback for the installed
/// version when Windows Installer has no Freefall product (a development run).
pub const VERSION: &str = env!("CARGO_PKG_VERSION");

/// The platform the brain's updater reports for Windows x64.
pub const PLATFORM: &str = "windows-x64";

/// The brain's module: `python -m freefall.cli update ...`.
pub const MODULE: [&str; 2] = ["-m", "freefall.cli"];

pub const PROMPT_TITLE: &str = "Freefall update";

pub const UNREADABLE: &str = "Freefall could not read the update check's answer. Try again later.";

/// The note shown on the "Restart and install?" prompt of an unsigned build:
/// the signed manifest and SHA-256 stood in for a signature, and Windows
/// asks to allow the per-machine install.
pub const UNSIGNED_NOTE: &str = "This build is not signed. Freefall checked the signed update manifest and the download's SHA-256 instead. When the update installs, Windows asks you to allow Freefall to make changes.";

pub const RUNNING_BROKEN: &str =
    "Your installed Freefall's signature does not verify; reinstall from the releases page.";

pub const STOP_TASK_FIRST: &str = "Stop the current task first. Freefall restarts to install the update.";

pub const NOT_INSTALLED: &str = "The bundled brain is missing; reinstall Freefall.";

pub const NO_KEY_DEFAULT: &str = "This build cannot verify updates.";
pub const NO_BUILD_DEFAULT: &str = "There is no build for this computer.";
pub const UP_TO_DATE: &str = "Freefall is up to date.";

/// Two brain failures in a row after an update offer the previous version.
pub const FAILURES_BEFORE_ROLLBACK: u32 = 2;

// ------------------------------------------------------------------ versions

/// MAJOR.MINOR.PATCH, nothing else (no "v", no suffix).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub struct Version {
    pub major: u32,
    pub minor: u32,
    pub patch: u32,
}

/// Parses "1.2.3": three numbers, at most six digits each, no leading zeros.
pub fn parse_version(text: &str) -> Option<Version> {
    let text = text.trim();
    let parts: Vec<&str> = text.split('.').collect();
    if parts.len() != 3 {
        return None;
    }
    let mut nums = [0u32; 3];
    for (i, p) in parts.iter().enumerate() {
        if p.is_empty() || p.len() > 6 || !p.bytes().all(|b| b.is_ascii_digit()) {
            return None;
        }
        if p.len() > 1 && p.starts_with('0') {
            return None;
        }
        nums[i] = p.parse().ok()?;
    }
    Some(Version {
        major: nums[0],
        minor: nums[1],
        patch: nums[2],
    })
}

/// True only for a strictly newer, well-formed version: never a downgrade
/// or a reinstall of the same one.
pub fn is_newer(candidate: &str, than: &str) -> bool {
    match (parse_version(candidate), parse_version(than)) {
        (Some(c), Some(cur)) => c > cur,
        _ => false,
    }
}

// ------------------------------------------------------------------- offers

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Asset {
    pub name: String,
    pub size: u64,
    pub sha256: String,
    /// The Authenticode publisher the manifest names (None: unsigned build).
    pub publisher: Option<String>,
}

/// A verified newer release (from `check`), or a verified file on disk
/// (from `download`).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Offer {
    pub current: String,
    pub version: String,
    pub tag: String,
    pub notes_url: Option<String>,
    pub releases_url: Option<String>,
    pub asset: Asset,
    pub path: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Outcome {
    Available(Offer),
    Downloaded(Offer),
    UpToDate(String),
    /// This build ships no update key: nothing can be verified, nothing was asked.
    NoKey(String, Option<String>),
    NoBuild(String),
    Failed(String, Option<String>),
}

/// The last line starting with `{`: the brain prints one JSON object there
/// (a note about the local test feed may come before it).
pub fn last_json_line(data: &str) -> Option<&str> {
    data.lines().rev().find(|l| l.starts_with('{'))
}

/// A path as Windows writes them: `C:\...`, `C:/...` or a UNC `\\host\share`.
pub fn windows_absolute(path: &str) -> bool {
    let b = path.as_bytes();
    if b.starts_with(b"\\\\") {
        return true;
    }
    b.len() >= 3 && b[0].is_ascii_alphabetic() && b[1] == b':' && (b[2] == b'\\' || b[2] == b'/')
}

/// Parse the one JSON object `update check|download --json` prints. Any
/// surprise is a plain failure, and an offer that is not strictly newer
/// than `current` is refused here too.
pub fn parse_outcome(data: &str, current: &str) -> Outcome {
    let Some(line) = last_json_line(data) else {
        return Outcome::Failed(UNREADABLE.into(), None);
    };
    let Ok(raw) = serde_json::from_str::<serde_json::Value>(line) else {
        return Outcome::Failed(UNREADABLE.into(), None);
    };
    let releases = raw.get("releases_url").and_then(|v| v.as_str()).map(str::to_string);
    let status = raw.get("status").and_then(|v| v.as_str()).unwrap_or("");
    let message = raw.get("message").and_then(|v| v.as_str());
    match status {
        "up_to_date" => Outcome::UpToDate(message.unwrap_or(UP_TO_DATE).into()),
        "no_key" => Outcome::NoKey(message.unwrap_or(NO_KEY_DEFAULT).into(), releases),
        "no_build" => Outcome::NoBuild(message.unwrap_or(NO_BUILD_DEFAULT).into()),
        "error" => Outcome::Failed(
            raw.get("error").and_then(|v| v.as_str()).unwrap_or(UNREADABLE).into(),
            releases,
        ),
        "available" | "downloaded" => {
            let version = raw.get("version").and_then(|v| v.as_str());
            let tag = raw.get("tag").and_then(|v| v.as_str());
            let asset = raw.get("asset");
            let (Some(v), Some(tag), Some(asset)) = (version, tag, asset) else {
                return Outcome::Failed(UNREADABLE.into(), releases);
            };
            let name = asset.get("name").and_then(|x| x.as_str());
            let size = asset.get("size").and_then(|x| x.as_u64());
            let sha = asset.get("sha256").and_then(|x| x.as_str());
            let publisher = asset.get("publisher").and_then(|x| x.as_str()).map(str::to_string);
            let (Some(name), Some(size), Some(sha)) = (name, size, sha) else {
                return Outcome::Failed(UNREADABLE.into(), releases);
            };
            if tag != format!("v{v}") || size == 0 || sha.len() != 64 {
                return Outcome::Failed(UNREADABLE.into(), releases);
            }
            if !is_newer(v, current) {
                return Outcome::Failed(
                    format!("The update would not be newer than {current}, so it was refused."),
                    releases,
                );
            }
            let offer = Offer {
                current: current.to_string(),
                version: v.to_string(),
                tag: tag.to_string(),
                notes_url: raw.get("notes_url").and_then(|x| x.as_str()).map(str::to_string),
                releases_url: releases.clone(),
                asset: Asset {
                    name: name.to_string(),
                    size,
                    sha256: sha.to_string(),
                    publisher,
                },
                path: raw.get("path").and_then(|x| x.as_str()).map(str::to_string),
            };
            if status == "available" {
                return Outcome::Available(offer);
            }
            match &offer.path {
                Some(p) if windows_absolute(p) => Outcome::Downloaded(offer),
                _ => Outcome::Failed(UNREADABLE.into(), releases),
            }
        }
        _ => Outcome::Failed(UNREADABLE.into(), releases),
    }
}

/// Download progress line on stderr: {"progress": N, "total": M}.
pub fn progress(line: &str) -> Option<(u64, u64)> {
    let v: serde_json::Value = serde_json::from_str(line.trim()).ok()?;
    let done = v.get("progress")?.as_u64()?;
    let total = v.get("total")?.as_u64()?;
    if total == 0 {
        return None;
    }
    Some((done, total))
}

// ----------------------------------------------------------------- commands

pub fn check_args(current: &str) -> Vec<String> {
    MODULE
        .iter()
        .map(|s| s.to_string())
        .chain(
            [
                "update",
                "check",
                "--json",
                "--current",
                current,
                "--platform",
                PLATFORM,
            ]
            .map(String::from),
        )
        .collect()
}

pub fn download_args(current: &str, to: &str) -> Vec<String> {
    MODULE
        .iter()
        .map(|s| s.to_string())
        .chain(
            [
                "update",
                "download",
                "--json",
                "--progress",
                "--current",
                current,
                "--platform",
                PLATFORM,
                "--to",
                to,
            ]
            .map(String::from),
        )
        .collect()
}

// ------------------------------------------------------ when to check & next

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Trigger {
    /// "Check for Updates…" in the tray menu.
    User,
    /// The opt-in daily check (Set up… > What is sent); off by default.
    Daily,
}

/// Whether the daily check should ask GitHub now. Off (the default): never.
/// On: at most once a day (`last_check` is unix seconds, None: never). A
/// user click always checks.
pub fn should_check(trigger: Trigger, daily_opt_in: bool, last_check: Option<u64>, now: u64) -> bool {
    match trigger {
        Trigger::User => true,
        Trigger::Daily => {
            if !daily_opt_in {
                return false;
            }
            match last_check {
                None => true,
                Some(last) => now >= last.saturating_add(24 * 3600) || now < last,
            }
        }
    }
}

/// What the app does with a check's answer. The daily check only tells the
/// user; it never downloads on its own.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Next {
    AskToDownload,
    NotifyOnly,
    TellUser(String),
    StayQuiet,
}

pub fn next(after: &Outcome, trigger: Trigger) -> Next {
    match (after, trigger) {
        (Outcome::Available(_), Trigger::User) => Next::AskToDownload,
        (Outcome::Available(_), Trigger::Daily) => Next::NotifyOnly,
        (Outcome::UpToDate(m), Trigger::User)
        | (Outcome::NoBuild(m), Trigger::User)
        | (Outcome::NoKey(m, _), Trigger::User)
        | (Outcome::Failed(m, _), Trigger::User) => Next::TellUser(m.clone()),
        (Outcome::Downloaded(_), _) => Next::AskToDownload,
        _ => Next::StayQuiet,
    }
}

/// The one line the Ask page shows when the daily check found a release.
pub fn notice_line(offer: &Offer) -> String {
    format!("Freefall {} is available (you have {}).", offer.version, offer.current)
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum InstallGate {
    Ready,
    WaitForTask(&'static str),
}

/// Restarting stops the brain and the session: never while a task runs.
pub fn install_gate(task_running: bool) -> InstallGate {
    if task_running {
        InstallGate::WaitForTask(STOP_TASK_FIRST)
    } else {
        InstallGate::Ready
    }
}

// -------------------------------------------------------------------- trust

/// What Authenticode says about a file.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Signature {
    /// No Authenticode signature at all (the unsigned release today).
    Unsigned,
    /// A signature is there: does it verify, and who is the signer?
    Signed { valid: bool, publisher: Option<String> },
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Trust {
    /// `note`: what the user should know (an unsigned build: the signed
    /// manifest plus the SHA-256 stood in for a signature).
    Accept {
        note: Option<String>,
    },
    Refuse(String),
}

/// The rule: a running build signed by a publisher P accepts only an
/// installer signed by P, and the signed manifest must name P too. An
/// unsigned (or validly signed but nameless) running build relies on the
/// signed manifest plus the SHA-256 and says so, but only when its own
/// signature is not broken: a tampered install has no rule to trust by.
pub fn trust(running: &Signature, candidate: &Signature, manifest_publisher: Option<&str>) -> Trust {
    let (running_valid, running_publisher) = match running {
        Signature::Unsigned => (true, None),
        Signature::Signed { valid, publisher } => (*valid, publisher.as_deref()),
    };
    if !running_valid {
        return Trust::Refuse(RUNNING_BROKEN.into());
    }
    let candidate_valid = match candidate {
        Signature::Unsigned => true,
        Signature::Signed { valid, .. } => *valid,
    };
    if !candidate_valid {
        return Trust::Refuse("The downloaded installer's signature is broken, so it was not installed.".into());
    }
    if let Some(p) = running_publisher.filter(|p| !p.is_empty()) {
        let candidate_publisher = match candidate {
            Signature::Signed { publisher, .. } => publisher.as_deref(),
            Signature::Unsigned => None,
        };
        if candidate_publisher != Some(p) {
            return Trust::Refuse(format!(
                "The downloaded installer is signed by a different publisher ({}), so it was not installed.",
                candidate_publisher.unwrap_or("none")
            ));
        }
        if manifest_publisher != Some(p) {
            return Trust::Refuse(format!(
                "The signed manifest names another publisher ({}), so the update was not installed.",
                manifest_publisher.unwrap_or("none")
            ));
        }
        return Trust::Accept { note: None };
    }
    Trust::Accept {
        note: Some(UNSIGNED_NOTE.into()),
    }
}

/// Seconds since the unix epoch (the daily check's clock).
pub fn now_secs() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

// ------------------------------------------------------------- update state

/// The profile's update state file (`%LOCALAPPDATA%\Freefall\update-state.json`).
pub fn state_path(profile: &Path) -> std::path::PathBuf {
    profile.join("update-state.json")
}

/// Where the brain's download puts the verified MSI.
pub fn updates_dir(profile: &Path) -> std::path::PathBuf {
    profile.join("Updates")
}

/// The previous version's cached MSI, kept in the profile for a rollback.
pub fn previous_msi(profile: &Path) -> std::path::PathBuf {
    profile.join("Freefall-previous.msi")
}

/// The PowerShell install helper the app writes and starts on install.
pub fn helper_path(profile: &Path) -> std::path::PathBuf {
    profile.join("Freefall-install.ps1")
}

/// profile/update-state.json: which version was installed over which, the
/// MSI that goes back, and how the new build's brain has done since.
#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct State {
    pub from_version: String,
    pub to_version: String,
    /// The previous version's MSI, kept for the rollback.
    pub previous_msi: String,
    #[serde(default)]
    pub launches: u32,
    #[serde(default)]
    pub brain_failures: u32,
    #[serde(default)]
    pub healthy: bool,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Health {
    NothingPending,
    Confirmed,
    Watching(u32),
    /// The new build's brain failed twice in a row: offer to go back.
    OfferRollback(String),
}

pub fn load_state(path: &Path) -> Option<State> {
    let text = std::fs::read_to_string(path).ok()?;
    serde_json::from_str(&text).ok()
}

pub fn save_state(path: &Path, s: &State) -> Result<(), String> {
    if let Some(dir) = path.parent() {
        std::fs::create_dir_all(dir).map_err(|e| format!("cannot create {}: {e}", dir.display()))?;
    }
    let text = serde_json::to_string_pretty(s).map_err(|e| format!("cannot write update state: {e}"))?;
    std::fs::write(path, text).map_err(|e| format!("cannot write {}: {e}", path.display()))
}

pub fn clear_state(path: &Path) {
    let _ = std::fs::remove_file(path);
}

/// The launch marker: the new build counts its launches.
pub fn record_launch(path: &Path, version: &str) {
    if let Some(mut s) = load_state(path)
        && s.to_version == version
        && !s.healthy
    {
        s.launches += 1;
        let _ = save_state(path, &s);
    }
}

/// The brain's health after an update: one good start confirms it; two
/// failures in a row offer the previous version. Builds that were not just
/// installed by the updater are left alone.
pub fn record_brain(path: &Path, ok: bool, version: &str) -> Health {
    let Some(mut s) = load_state(path) else {
        return Health::NothingPending;
    };
    if s.to_version != version {
        return Health::NothingPending;
    }
    if s.healthy {
        return Health::Confirmed;
    }
    if ok {
        s.healthy = true;
        s.brain_failures = 0;
        let _ = save_state(path, &s);
        return Health::Confirmed;
    }
    s.brain_failures += 1;
    let _ = save_state(path, &s);
    if s.brain_failures >= FAILURES_BEFORE_ROLLBACK && Path::new(&s.previous_msi).is_file() {
        return Health::OfferRollback(s.from_version);
    }
    Health::Watching(s.brain_failures)
}

/// The version the rollback goes back to, when the state asks for it and
/// the previous MSI is still on this PC.
pub fn rollback_version(path: &Path) -> Option<String> {
    let s = load_state(path)?;
    if s.healthy || s.brain_failures < FAILURES_BEFORE_ROLLBACK || !Path::new(&s.previous_msi).is_file() {
        return None;
    }
    Some(s.from_version)
}

// ------------------------------------------------------------------ prompts

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PromptKind {
    Download,
    Restart,
    Rollback,
    Notice,
    Error,
}

impl PromptKind {
    pub fn as_str(&self) -> &'static str {
        match self {
            PromptKind::Download => "download",
            PromptKind::Restart => "restart",
            PromptKind::Rollback => "rollback",
            PromptKind::Notice => "notice",
            PromptKind::Error => "error",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PromptAction {
    Download,
    Later,
    ReleaseNotes,
    Restart,
    Rollback,
    Keep,
    Ok,
    ViewReleases,
}

impl PromptAction {
    pub fn as_str(&self) -> &'static str {
        match self {
            PromptAction::Download => "download",
            PromptAction::Later => "later",
            PromptAction::ReleaseNotes => "notes",
            PromptAction::Restart => "restart",
            PromptAction::Rollback => "rollback",
            PromptAction::Keep => "keep",
            PromptAction::Ok => "ok",
            PromptAction::ViewReleases => "releases",
        }
    }

    /// The action a page's message names (None: not one of ours).
    pub fn parse(text: &str) -> Option<PromptAction> {
        match text {
            "download" => Some(PromptAction::Download),
            "later" => Some(PromptAction::Later),
            "notes" => Some(PromptAction::ReleaseNotes),
            "restart" => Some(PromptAction::Restart),
            "rollback" => Some(PromptAction::Rollback),
            "keep" => Some(PromptAction::Keep),
            "ok" => Some(PromptAction::Ok),
            "releases" => Some(PromptAction::ViewReleases),
            _ => None,
        }
    }
}

/// An explicit prompt: the title, the detail and the buttons with what
/// each one does. The prompt window draws it; nothing is assumed.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Prompt {
    pub kind: PromptKind,
    pub title: String,
    pub detail: String,
    pub buttons: Vec<(String, PromptAction)>,
}

/// "123 bytes", "1.5 MB": decimal, one decimal for KB, MB and GB.
pub fn size_words(bytes: u64) -> String {
    if bytes < 1000 {
        return if bytes == 1 {
            "1 byte".into()
        } else {
            format!("{bytes} bytes")
        };
    }
    let b = bytes as f64;
    if b < 1_000_000.0 {
        format!("{:.1} KB", b / 1_000.0)
    } else if b < 1_000_000_000.0 {
        format!("{:.1} MB", b / 1_000_000.0)
    } else {
        format!("{:.1} GB", b / 1_000_000_000.0)
    }
}

pub fn download_prompt(o: &Offer) -> Prompt {
    Prompt {
        kind: PromptKind::Download,
        title: format!(
            "Freefall {} is available (you have {}). Download?",
            o.version, o.current
        ),
        detail: format!(
            "{} from GitHub. Freefall checks its signature before anything is installed.",
            size_words(o.asset.size)
        ),
        buttons: vec![
            ("Download".into(), PromptAction::Download),
            ("Later".into(), PromptAction::Later),
            ("Release notes".into(), PromptAction::ReleaseNotes),
        ],
    }
}

pub fn restart_prompt(o: &Offer, note: Option<&str>) -> Prompt {
    let mut detail = format!(
        "Freefall {} is downloaded and verified. Freefall quits and opens again.",
        o.version
    );
    if let Some(n) = note {
        detail.push_str("\n\n");
        detail.push_str(n);
    }
    Prompt {
        kind: PromptKind::Restart,
        title: "Ready. Restart and install?".into(),
        detail,
        buttons: vec![
            ("Restart".into(), PromptAction::Restart),
            ("Later".into(), PromptAction::Later),
        ],
    }
}

pub fn rollback_prompt(current: &str, to: &str) -> Prompt {
    Prompt {
        kind: PromptKind::Rollback,
        title: format!("Go back to Freefall {to}?"),
        detail: format!(
            "Freefall {current}'s brain did not start twice in a row. Going back restores the version you had before the update."
        ),
        buttons: vec![
            (format!("Go back to {to}"), PromptAction::Rollback),
            (format!("Keep {current}"), PromptAction::Keep),
        ],
    }
}

fn ok_or_releases(releases: Option<&str>) -> Vec<(String, PromptAction)> {
    let mut buttons = vec![("OK".to_string(), PromptAction::Ok)];
    if releases.is_some() {
        buttons.push(("View releases".into(), PromptAction::ViewReleases));
    }
    buttons
}

/// Words with nothing to do: the words are the title.
pub fn tell_prompt(words: &str, releases: Option<&str>) -> Prompt {
    Prompt {
        kind: PromptKind::Notice,
        title: words.to_string(),
        detail: String::new(),
        buttons: ok_or_releases(releases),
    }
}

/// A refusal or failure: "Freefall could not update" and what happened.
pub fn fail_prompt(words: &str, releases: Option<&str>) -> Prompt {
    Prompt {
        kind: PromptKind::Error,
        title: "Freefall could not update".into(),
        detail: words.to_string(),
        buttons: ok_or_releases(releases),
    }
}

// -------------------------------------------------------- phase and menu

/// Where the built-in updater is. The tray menu's title follows it.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Phase {
    Idle,
    Checking,
    Available(Offer),
    Downloading {
        offer: Offer,
        percent: u32,
    },
    Ready {
        offer: Offer,
        msi: String,
        note: Option<String>,
    },
    Installing,
}

pub fn menu_title(phase: &Phase) -> String {
    match phase {
        Phase::Idle => "Check for Updates…".into(),
        Phase::Checking => "Checking for Updates…".into(),
        Phase::Available(o) => format!("Download Freefall {}…", o.version),
        Phase::Downloading { offer, percent } => {
            format!("Downloading Freefall {}… {percent}%", offer.version)
        }
        Phase::Ready { offer, .. } => format!("Restart to Install Freefall {}…", offer.version),
        Phase::Installing => "Installing…".into(),
    }
}

pub fn menu_enabled(phase: &Phase) -> bool {
    !matches!(phase, Phase::Checking | Phase::Downloading { .. } | Phase::Installing)
}

pub fn rollback_title(to: &str) -> String {
    format!("Go back to Freefall {to}…")
}

/// Percent of the download done (0-100), never 0 for a non-empty file.
pub fn percent(done: u64, total: u64) -> u32 {
    if total == 0 {
        return 0;
    }
    ((done.saturating_mul(100)) / total).min(100) as u32
}

#[cfg(test)]
mod tests {
    use super::*;

    const SHA: &str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";

    fn json(status: &str, version: &str, tag: Option<&str>, path: Option<&str>) -> String {
        let t = tag.map(str::to_string).unwrap_or_else(|| format!("v{version}"));
        let mut s = format!(
            "{{\"status\":\"{status}\",\"current\":\"0.2.0\",\"version\":\"{version}\",\"tag\":\"{t}\",\
\"notes_url\":\"https://github.com/o/freefall/releases/tag/{t}\",\
\"releases_url\":\"https://github.com/o/freefall/releases\",\
\"asset\":{{\"name\":\"Freefall-windows-x64.msi\",\"size\":123,\"sha256\":\"{SHA}\",\"publisher\":null}}"
        );
        if let Some(p) = path {
            s.push_str(&format!(",\"path\":\"{}\"", p.replace('\\', "\\\\")));
        }
        s.push('}');
        s
    }

    #[test]
    fn version_compare() {
        assert!(parse_version("0.10.0") > parse_version("0.9.9"));
        assert!(parse_version("1.0.0") > parse_version("0.99.99"));
        assert!(parse_version("0.2.1") > parse_version("0.2.0"));
        assert_eq!(parse_version("0.2.0"), parse_version("0.2.0"));
        for bad in [
            "0.2",
            "v0.2.0",
            "0.2.0-rc1",
            "01.2.3",
            "",
            "1.2.3.4",
            "a.b.c",
            "1..3",
            "1234567.0.0",
        ] {
            assert!(parse_version(bad).is_none(), "{bad}");
        }
        assert!(is_newer("0.3.0", "0.2.0"));
        assert!(!is_newer("0.2.0", "0.2.0"), "never a reinstall");
        assert!(!is_newer("0.1.9", "0.2.0"), "never a downgrade");
        assert!(!is_newer("garbage", "0.2.0"));
        assert!(!is_newer("0.3.0", "garbage"));
    }

    #[test]
    fn opt_in_off_means_no_automatic_check() {
        let now = 1_800_000_000;
        assert!(!should_check(Trigger::Daily, false, None, now));
        assert!(!should_check(Trigger::Daily, false, Some(now - 90 * 86400), now));
        assert!(
            should_check(Trigger::User, false, Some(now), now),
            "a click always checks"
        );
    }

    #[test]
    fn daily_check_at_most_once_a_day() {
        let now = 1_800_000_000;
        assert!(should_check(Trigger::Daily, true, None, now));
        assert!(!should_check(Trigger::Daily, true, Some(now - 3600), now));
        assert!(should_check(Trigger::Daily, true, Some(now - 86400), now));
        assert!(
            should_check(Trigger::Daily, true, Some(now + 3600), now),
            "clock went back"
        );
    }

    #[test]
    fn daily_check_never_downloads_on_its_own() {
        let offer = parse_outcome(&json("available", "0.3.0", None, None), "0.2.0");
        assert_eq!(next(&offer, Trigger::Daily), Next::NotifyOnly);
        assert_eq!(next(&offer, Trigger::User), Next::AskToDownload);
        assert_eq!(next(&Outcome::UpToDate("up".into()), Trigger::Daily), Next::StayQuiet);
        assert_eq!(
            next(&Outcome::Failed("x".into(), None), Trigger::Daily),
            Next::StayQuiet
        );
        assert_eq!(
            next(&Outcome::UpToDate("up".into()), Trigger::User),
            Next::TellUser("up".into())
        );
        assert_eq!(
            next(&Outcome::Failed("no net".into(), None), Trigger::User),
            Next::TellUser("no net".into())
        );
        if let Outcome::Available(o) = &offer {
            assert_eq!(notice_line(o), "Freefall 0.3.0 is available (you have 0.2.0).");
        }
    }

    #[test]
    fn session_active_means_install_waits() {
        assert_eq!(install_gate(true), InstallGate::WaitForTask(STOP_TASK_FIRST));
        assert_eq!(install_gate(false), InstallGate::Ready);
        assert!(STOP_TASK_FIRST.starts_with("Stop the current task first"));
    }

    #[test]
    fn parses_available_and_downloaded() {
        let Outcome::Available(o) = parse_outcome(&json("available", "0.3.0", None, None), "0.2.0") else {
            panic!("expected available");
        };
        assert_eq!(
            (o.version.as_str(), o.tag.as_str(), o.asset.size),
            ("0.3.0", "v0.3.0", 123)
        );
        assert_eq!(o.asset.publisher, None);
        assert_eq!(
            o.releases_url.as_deref(),
            Some("https://github.com/o/freefall/releases")
        );
        let d = parse_outcome(
            &json(
                "downloaded",
                "0.3.0",
                None,
                Some("C:\\Users\\me\\AppData\\Local\\Freefall\\Updates\\a.msi"),
            ),
            "0.2.0",
        );
        let Outcome::Downloaded(o2) = d else {
            panic!("expected downloaded");
        };
        assert_eq!(
            o2.path.as_deref(),
            Some("C:\\Users\\me\\AppData\\Local\\Freefall\\Updates\\a.msi")
        );
    }

    #[test]
    fn parses_other_statuses() {
        let up = r#"{"status":"up_to_date","message":"Freefall is up to date."}"#;
        assert_eq!(
            parse_outcome(up, "0.2.0"),
            Outcome::UpToDate("Freefall is up to date.".into())
        );
        let err =
            r#"{"status":"error","error":"The update is not signed by Freefall's update key, so it was refused."}"#;
        assert_eq!(
            parse_outcome(err, "0.2.0"),
            Outcome::Failed(
                "The update is not signed by Freefall's update key, so it was refused.".into(),
                None
            )
        );
        let nokey = r#"{"status":"no_key","message":"m","releases_url":"https://github.com/o/freefall/releases"}"#;
        assert_eq!(
            parse_outcome(nokey, "0.2.0"),
            Outcome::NoKey("m".into(), Some("https://github.com/o/freefall/releases".into()))
        );
        let nobuild = r#"{"status":"no_build","message":"none"}"#;
        assert_eq!(parse_outcome(nobuild, "0.2.0"), Outcome::NoBuild("none".into()));
    }

    #[test]
    fn parse_failures_are_plain() {
        let bad = [
            String::new(),
            "not json".into(),
            "{}".into(),
            r#"{"status":"surprise"}"#.into(),
            r#"{"status":"available"}"#.into(),
            json("available", "0.3.0", Some("v9.9.9"), None),
            json("downloaded", "0.3.0", None, None),
            json("downloaded", "0.3.0", None, Some("relative/x.msi")),
            r#"{"status":"available","version":"0.3.0","tag":"v0.3.0","asset":{"name":"x","size":0,"sha256":"ab"}}"#
                .into(),
        ];
        for d in bad {
            let got = parse_outcome(&d, "0.2.0");
            assert!(
                got == Outcome::Failed(UNREADABLE.into(), None)
                    || got == Outcome::Failed(UNREADABLE.into(), Some("https://github.com/o/freefall/releases".into())),
                "{d}"
            );
        }
    }

    #[test]
    fn refuses_offer_that_is_not_newer() {
        for v in ["0.2.0", "0.1.0"] {
            let Outcome::Failed(why, _) = parse_outcome(&json("available", v, None, None), "0.2.0") else {
                panic!("expected refusal for {v}");
            };
            assert!(why.contains("not be newer"), "{why}");
        }
    }

    #[test]
    fn last_json_line_wins() {
        let d = format!(
            "note: update feed is the local test feed\n{}",
            json("available", "0.3.0", None, None)
        );
        assert!(matches!(parse_outcome(&d, "0.2.0"), Outcome::Available(_)));
    }

    #[test]
    fn progress_lines() {
        let p = progress(r#"{"progress": 50, "total": 200}"#);
        assert_eq!(p, Some((50, 200)));
        assert_eq!(progress("note: x"), None);
        assert_eq!(progress(r#"{"progress": 1, "total": 0}"#), None);
        assert_eq!(percent(50, 200), 25);
        assert_eq!(percent(0, 0), 0);
    }

    #[test]
    fn arguments_are_the_brain_update_commands() {
        assert_eq!(
            check_args("0.2.0"),
            [
                "-m",
                "freefall.cli",
                "update",
                "check",
                "--json",
                "--current",
                "0.2.0",
                "--platform",
                "windows-x64"
            ]
        );
        let d = download_args("0.2.0", "C:\\p\\Updates");
        let head: Vec<&str> = d[..3].iter().map(String::as_str).collect();
        assert_eq!(head, ["-m", "freefall.cli", "update"]);
        let tail: Vec<&str> = d[d.len() - 2..].iter().map(String::as_str).collect();
        assert_eq!(tail, ["--to", "C:\\p\\Updates"]);
        assert!(d.windows(2).any(|w| w == ["--platform", "windows-x64"]));
        assert!(d.iter().any(|a| a == "--progress"));
    }

    #[test]
    fn windows_paths_are_absolute_or_refused() {
        assert!(windows_absolute("C:\\Users\\me\\a.msi"));
        assert!(windows_absolute("D:/Updates/a.msi"));
        assert!(windows_absolute("\\\\server\\share\\a.msi"));
        assert!(!windows_absolute("relative\\x.msi"));
        assert!(!windows_absolute("/Users/me/a.msi"));
        assert!(!windows_absolute("C:"));
    }

    #[test]
    fn trust_table() {
        let signed = |p: &str| Signature::Signed {
            valid: true,
            publisher: Some(p.into()),
        };
        let running = signed("Freefall");
        let other = signed("Someone Else");
        assert_eq!(
            trust(&running, &running, Some("Freefall")),
            Trust::Accept { note: None }
        );
        match trust(&running, &other, Some("Freefall")) {
            Trust::Refuse(w) => assert!(w.contains("different publisher"), "{w}"),
            other => panic!("other publisher accepted: {other:?}"),
        }
        match trust(&running, &running, Some("Someone Else")) {
            Trust::Refuse(w) => assert!(w.contains("signed manifest names another publisher"), "{w}"),
            other => panic!("manifest publisher mismatch accepted: {other:?}"),
        }
        assert!(matches!(trust(&running, &running, None), Trust::Refuse(_)));
        assert!(matches!(
            trust(&running, &Signature::Unsigned, Some("Freefall")),
            Trust::Refuse(_)
        ));
        assert!(matches!(
            trust(
                &Signature::Unsigned,
                &Signature::Signed {
                    valid: false,
                    publisher: None
                },
                None
            ),
            Trust::Refuse(_)
        ));
        assert_eq!(
            trust(&Signature::Unsigned, &Signature::Unsigned, None),
            Trust::Accept {
                note: Some(UNSIGNED_NOTE.into())
            }
        );
        assert!(UNSIGNED_NOTE.contains("not signed"));
        let tampered = Signature::Signed {
            valid: false,
            publisher: Some("Freefall".into()),
        };
        assert_eq!(
            trust(&tampered, &Signature::Unsigned, None),
            Trust::Refuse(RUNNING_BROKEN.into())
        );
        assert_eq!(
            trust(&tampered, &running, Some("Freefall")),
            Trust::Refuse(RUNNING_BROKEN.into())
        );
        assert_eq!(
            RUNNING_BROKEN,
            "Your installed Freefall's signature does not verify; reinstall from the releases page."
        );
    }

    fn temp_dir(name: &str) -> std::path::PathBuf {
        let dir = std::env::temp_dir().join(format!("freefall-update-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn state_counts_launches_and_offers_rollback_after_two_failures() {
        let dir = temp_dir("state");
        let state = dir.join("update-state.json");
        let previous = dir.join("Freefall-previous.msi");
        std::fs::write(&previous, b"old msi").unwrap();
        let s = State {
            from_version: "0.2.0".into(),
            to_version: "0.3.0".into(),
            previous_msi: previous.display().to_string(),
            launches: 0,
            brain_failures: 0,
            healthy: false,
        };
        save_state(&state, &s).unwrap();
        assert_eq!(load_state(&state), Some(s.clone()));
        record_launch(&state, "0.3.0");
        record_launch(&state, "0.3.0");
        assert_eq!(load_state(&state).unwrap().launches, 2);
        record_launch(&state, "0.4.0");
        assert_eq!(load_state(&state).unwrap().launches, 2, "another version is left alone");
        assert_eq!(record_brain(&state, false, "0.3.0"), Health::Watching(1));
        assert_eq!(rollback_version(&state), None);
        assert_eq!(
            record_brain(&state, false, "0.3.0"),
            Health::OfferRollback("0.2.0".into())
        );
        assert_eq!(rollback_version(&state), Some("0.2.0".into()));
        // A previous MSI that is gone offers nothing to go back to.
        let kept = load_state(&state).unwrap();
        std::fs::remove_file(&previous).unwrap();
        assert_eq!(rollback_version(&state), None);
        assert_eq!(record_brain(&state, false, "0.3.0"), Health::Watching(3));
        std::fs::write(&previous, b"old msi").unwrap();
        save_state(&state, &kept).unwrap();
        clear_state(&state);
        assert_eq!(load_state(&state), None);
        assert_eq!(rollback_version(&state), None);
        assert_eq!(record_brain(&state, false, "0.3.0"), Health::NothingPending);
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn healthy_brain_confirms_and_no_rollback_is_offered() {
        let dir = temp_dir("healthy");
        let state = dir.join("update-state.json");
        let previous = dir.join("Freefall-previous.msi");
        std::fs::write(&previous, b"old msi").unwrap();
        save_state(
            &state,
            &State {
                from_version: "0.2.0".into(),
                to_version: "0.3.0".into(),
                previous_msi: previous.display().to_string(),
                launches: 0,
                brain_failures: 0,
                healthy: false,
            },
        )
        .unwrap();
        assert_eq!(record_brain(&state, false, "0.3.0"), Health::Watching(1));
        assert_eq!(record_brain(&state, true, "0.3.0"), Health::Confirmed);
        assert_eq!(record_brain(&state, false, "0.3.0"), Health::Confirmed);
        assert_eq!(rollback_version(&state), None);
        assert_eq!(record_brain(&state, false, "9.9.9"), Health::NothingPending);
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn prompts_are_explicit() {
        let Outcome::Available(o) = parse_outcome(&json("available", "0.3.0", None, None), "0.2.0") else {
            panic!("expected available");
        };
        let p = download_prompt(&o);
        assert_eq!(p.title, "Freefall 0.3.0 is available (you have 0.2.0). Download?");
        assert!(p.detail.starts_with("123 bytes from GitHub."), "{}", p.detail);
        assert_eq!(
            p.buttons.iter().map(|(l, _)| l.as_str()).collect::<Vec<_>>(),
            ["Download", "Later", "Release notes"]
        );
        let p = restart_prompt(&o, Some(UNSIGNED_NOTE));
        assert_eq!(p.title, "Ready. Restart and install?");
        assert!(
            p.detail
                .contains("Freefall 0.3.0 is downloaded and verified. Freefall quits and opens again.")
        );
        assert!(p.detail.contains(UNSIGNED_NOTE));
        assert_eq!(
            p.buttons,
            vec![
                ("Restart".to_string(), PromptAction::Restart),
                ("Later".to_string(), PromptAction::Later)
            ]
        );
        let p = rollback_prompt("0.3.0", "0.2.0");
        assert_eq!(p.title, "Go back to Freefall 0.2.0?");
        assert!(p.detail.contains("did not start twice in a row"));
        assert_eq!(
            p.buttons.iter().map(|(l, _)| l.as_str()).collect::<Vec<_>>(),
            ["Go back to 0.2.0", "Keep 0.3.0"]
        );
        let p = tell_prompt("Freefall is up to date.", None);
        assert_eq!(p.buttons.len(), 1);
        let p = tell_prompt("m", Some("https://github.com/o/freefall/releases"));
        assert_eq!(
            p.buttons.iter().map(|(l, a)| (l.as_str(), *a)).collect::<Vec<_>>(),
            [("OK", PromptAction::Ok), ("View releases", PromptAction::ViewReleases)]
        );
        let p = fail_prompt("The download stopped early. Try again.", None);
        assert_eq!(p.title, "Freefall could not update");
        assert_eq!(p.detail, "The download stopped early. Try again.");
        assert_eq!(PromptAction::parse("download"), Some(PromptAction::Download));
        assert_eq!(PromptAction::parse("notes"), Some(PromptAction::ReleaseNotes));
        assert_eq!(PromptAction::parse("releases"), Some(PromptAction::ViewReleases));
        assert_eq!(PromptAction::parse("bogus"), None);
        assert_eq!(size_words(1), "1 byte");
        assert_eq!(size_words(123), "123 bytes");
        assert_eq!(size_words(1_500_000), "1.5 MB");
        assert_eq!(size_words(109_283_428), "109.3 MB");
    }

    #[test]
    fn the_menu_follows_the_phase() {
        let Outcome::Available(o) = parse_outcome(&json("available", "0.3.0", None, None), "0.2.0") else {
            panic!("expected available");
        };
        assert_eq!(menu_title(&Phase::Idle), "Check for Updates…");
        assert_eq!(menu_title(&Phase::Checking), "Checking for Updates…");
        assert_eq!(menu_title(&Phase::Available(o.clone())), "Download Freefall 0.3.0…");
        assert_eq!(
            menu_title(&Phase::Downloading {
                offer: o.clone(),
                percent: 42
            }),
            "Downloading Freefall 0.3.0… 42%"
        );
        assert_eq!(
            menu_title(&Phase::Ready {
                offer: o.clone(),
                msi: "a.msi".into(),
                note: None
            }),
            "Restart to Install Freefall 0.3.0…"
        );
        assert_eq!(menu_title(&Phase::Installing), "Installing…");
        assert!(menu_enabled(&Phase::Idle));
        assert!(menu_enabled(&Phase::Available(o.clone())));
        assert!(menu_enabled(&Phase::Ready {
            offer: o.clone(),
            msi: "a.msi".into(),
            note: None
        }));
        assert!(!menu_enabled(&Phase::Checking));
        assert!(!menu_enabled(&Phase::Downloading {
            offer: o.clone(),
            percent: 1
        }));
        assert!(!menu_enabled(&Phase::Installing));
        assert_eq!(rollback_title("0.2.0"), "Go back to Freefall 0.2.0…");
    }
}
