//! Voice: push-to-talk audio levels, how the brain's audio errors read to
//! the user, and the on-device speech models. Pure and tested on any OS.
//!
//! Push to talk sends PCM16 24 kHz mono to the brain as media kind 2 (the
//! same format the macOS client sends); the brain transcribes it (cloud,
//! loopback Whisper or its own on-device model) and plans like typed text.
//! Spoken replies (`say` lines) are off by default and spoken by the
//! client's own voice (the system voice or a cloud voice).

use serde_json::{Value, json};

/// Push-to-talk sample rate: 24 kHz mono PCM16, as the protocol says.
pub const SAMPLE_RATE: u32 = 24_000;
/// Longest push to talk the brain transcribes (MAX_TALK_S in
/// server/session.py). Longer recordings are dropped with a clear error.
pub const MAX_TALK_S: f64 = 120.0;
/// Most PCM16 bytes one push to talk may send (24 kHz mono 16-bit, 120 s).
pub const MAX_TALK_BYTES: usize = SAMPLE_RATE as usize * 2 * MAX_TALK_S as usize;

/// RMS of PCM16 little-endian samples in 0..1 (the same as the macOS
/// client's `AudioLevel.rms`). Odd trailing bytes are ignored.
pub fn rms(pcm: &[u8]) -> f64 {
    let samples = pcm.len() / 2;
    if samples == 0 {
        return 0.0;
    }
    let mut sum = 0.0;
    for pair in pcm.chunks_exact(2).take(samples) {
        let v = i16::from_le_bytes([pair[0], pair[1]]) as f64 / 32768.0;
        sum += v * v;
    }
    (sum / samples as f64).sqrt()
}

/// RMS in dBFS, None while there is no sound at all.
pub fn rms_dbfs(pcm: &[u8]) -> Option<f64> {
    let r = rms(pcm);
    (r > 0.0).then(|| 20.0 * r.log10())
}

/// Level in 0..1 (dBFS -50..0 mapped linearly), which drives the
/// companion's listening rings. Silence is 0.
pub fn audio_level(pcm: &[u8]) -> f64 {
    match rms_dbfs(pcm) {
        Some(db) => ((db + 50.0) / 50.0).clamp(0.0, 1.0),
        None => 0.0,
    }
}

/// Why the microphone could not be opened: each says what to do about it.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum AudioStartError {
    /// Windows' microphone privacy setting blocks desktop apps.
    Permission,
    /// The PC has no input device at all.
    NoMicrophone,
    /// The device could not be opened (in use, unplugged, driver error).
    Unavailable,
}

impl AudioStartError {
    pub fn line(self) -> &'static str {
        match self {
            AudioStartError::Permission => {
                "Microphone access is blocked. Turn on Let desktop apps access your microphone in Settings > Privacy & security > Microphone."
            }
            AudioStartError::NoMicrophone => "No microphone was found. Plug one in, or keep typing.",
            AudioStartError::Unavailable => "Microphone unavailable. Keep typing instead.",
        }
    }
}

/// What went wrong with one spoken request, as the user should hear it.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum AudioProblem {
    /// The brain heard no speech in the recording (or none was sent).
    Silence,
    /// The microphone is blocked by Windows' privacy setting.
    MissingPermission,
    /// The speech service could not turn the recording into text.
    TranscriptionFailed,
    /// The speech service needs an API key.
    MissingKey,
    /// The recording ran past what the speech service takes.
    TooLong,
    /// The previous recording is still being transcribed.
    Busy,
    /// The on-device speech model or its runtime is missing.
    LocalSpeech,
    /// A task is running, so the brain took no new request.
    BusyTask,
    /// Anything else the brain said about audio.
    Other,
}

/// The brain's audio errors (`error` events) classified: None for every
/// other error (insert, bad_event for a bad command, ...).
pub fn classify_brain_error(code: &str, message: &str) -> Option<AudioProblem> {
    match code {
        "audio_empty" => Some(AudioProblem::Silence),
        "audio_busy" => Some(AudioProblem::Busy),
        "bad_event" if message.to_lowercase().contains("busy") => Some(AudioProblem::BusyTask),
        "audio" => Some(classify_audio(message)),
        _ => None,
    }
}

fn classify_audio(message: &str) -> AudioProblem {
    let lower = message.to_lowercase();
    if lower.contains("no speech heard") {
        AudioProblem::Silence
    } else if lower.contains("api key") {
        AudioProblem::MissingKey
    } else if lower.contains("transcribes at most") || lower.contains("ran past") {
        AudioProblem::TooLong
    } else if lower.contains("speech model")
        || lower.contains("speech-to-text server")
        || lower.contains("on-device speech")
    {
        AudioProblem::LocalSpeech
    } else if lower.contains("permission") || lower.contains("microphone access") {
        AudioProblem::MissingPermission
    } else {
        AudioProblem::TranscriptionFailed
    }
}

/// One plain line for the companion, the tray status and the page: silence,
/// a busy microphone, a busy task and missing permission have their own
/// words; the rest keep what the brain said (it names the vendor, the limit
/// or the missing model), with a plain fallback when it said nothing.
pub fn audio_line(problem: AudioProblem, detail: &str) -> String {
    let detail = detail.trim();
    match problem {
        AudioProblem::Silence => "No speech heard. Hold to talk and speak clearly.".into(),
        AudioProblem::Busy => "Still transcribing. Try again in a moment.".into(),
        AudioProblem::BusyTask => "A task is running. Press Stop first.".into(),
        AudioProblem::MissingPermission => AudioStartError::Permission.line().into(),
        AudioProblem::MissingKey => {
            if detail.is_empty() {
                "Voice needs an API key. You can still type.".into()
            } else {
                detail.to_string()
            }
        }
        AudioProblem::TooLong => {
            if detail.is_empty() {
                "That push to talk ran past 120 s. Say it in shorter parts, or type it.".into()
            } else {
                detail.to_string()
            }
        }
        AudioProblem::LocalSpeech => {
            if detail.is_empty() {
                "On-device speech is not ready. Download the speech model in Set up… > Voice, or type instead.".into()
            } else {
                detail.to_string()
            }
        }
        AudioProblem::TranscriptionFailed => {
            if detail.is_empty() {
                "Could not transcribe your speech. Try again, or type instead.".into()
            } else {
                detail.to_string()
            }
        }
        AudioProblem::Other => {
            if detail.is_empty() {
                "Could not transcribe or start the task. Try again, or type instead.".into()
            } else {
                detail.to_string()
            }
        }
    }
}

/// A speech model the brain can run on this PC (src/freefall/audio/local_speech.py).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct LocalSpeechModel {
    /// The brain's `--stt` spec.
    pub id: &'static str,
    pub name: &'static str,
    pub size: &'static str,
    pub note: &'static str,
}

/// The on-device models the setup page lists (the same four as macOS).
pub const LOCAL_SPEECH_MODELS: [LocalSpeechModel; 4] = [
    LocalSpeechModel {
        id: "parakeet:v3",
        name: "Parakeet v3",
        size: "670 MB",
        note: "Recommended. Accurate and quick, 25 European languages.",
    },
    LocalSpeechModel {
        id: "canary:180m-flash",
        name: "Canary 180M Flash",
        size: "580 MB",
        note: "Fastest, but misses more words. English, French, German or Spanish. Uses this PC's language by default.",
    },
    LocalSpeechModel {
        id: "whisper:small",
        name: "Whisper Small",
        size: "250 MB",
        note: "Smallest, 99 languages. About 2 s a sentence on an older PC; weak on single words.",
    },
    LocalSpeechModel {
        id: "whisper:turbo",
        name: "Whisper Turbo",
        size: "1.1 GB",
        note: "Accurate, 99 languages. Slow without a recent PC; uses up to 4 GB of memory.",
    },
];

/// The model setup suggests (local_speech.DEFAULT in the brain).
pub const DEFAULT_SPEECH_MODEL: &str = "parakeet:v3";

/// The OpenAI voice names the cloud reply voice offers.
pub const CLOUD_VOICES: [&str; 9] = [
    "alloy", "ash", "coral", "echo", "fable", "nova", "onyx", "sage", "shimmer",
];

/// The catalog entry for `id`, if setup offers it.
pub fn speech_model(id: &str) -> Option<&'static LocalSpeechModel> {
    LOCAL_SPEECH_MODELS.iter().find(|m| m.id == id)
}

/// True when speech-to-text stays on this PC: the loopback Whisper server
/// (`whisper-local`) or an on-device speech model (`parakeet:v3`, ...).
/// Live mode streams the microphone to its model, so it is off then.
pub fn voice_stays_local(spec: &str) -> bool {
    let spec = spec.trim();
    spec == "whisper-local" || speech_model(spec).is_some()
}

/// One line of `freefall speech-model` output: the state of a model, its
/// download progress or why it failed.
#[derive(Debug, Clone, PartialEq)]
pub enum SpeechModelState {
    Checking,
    Unavailable,
    Missing,
    Ready,
    Downloading(f64),
    Failed(String),
}

impl SpeechModelState {
    /// One `speech-model status|install|remove` line (`missing`, `ready`,
    /// `unavailable`, `progress 0.42`, `error why`). None for anything
    /// else (a model name, a blank line).
    pub fn from_line(line: &str) -> Option<SpeechModelState> {
        let parts: Vec<&str> = line.splitn(2, ' ').collect();
        let rest = parts.get(1).map(|s| s.trim()).filter(|s| !s.is_empty());
        Some(match parts[0] {
            "unavailable" | "needs-runtime" => SpeechModelState::Unavailable,
            "missing" => SpeechModelState::Missing,
            "ready" => SpeechModelState::Ready,
            "progress" => {
                let p = rest?.parse::<f64>().ok()?;
                SpeechModelState::Downloading(p.clamp(0.0, 1.0))
            }
            "error" => SpeechModelState::Failed(rest.unwrap_or("The speech model could not be installed.").to_string()),
            _ => return None,
        })
    }

    /// The short form the page draws: "checking", "unavailable",
    /// "missing", "ready", "downloading" or "failed".
    pub fn kind(&self) -> &'static str {
        match self {
            SpeechModelState::Checking => "checking",
            SpeechModelState::Unavailable => "unavailable",
            SpeechModelState::Missing => "missing",
            SpeechModelState::Ready => "ready",
            SpeechModelState::Downloading(_) => "downloading",
            SpeechModelState::Failed(_) => "failed",
        }
    }

    /// The progress 0..1 while downloading.
    pub fn progress(&self) -> Option<f64> {
        match self {
            SpeechModelState::Downloading(p) => Some(*p),
            _ => None,
        }
    }

    /// Why the download failed, when it did.
    pub fn error(&self) -> Option<&str> {
        match self {
            SpeechModelState::Failed(why) => Some(why),
            _ => None,
        }
    }
}

/// A `speech-model status` line: "<spec> ready" or "<spec> missing".
/// None for any other line.
pub fn speech_model_status(line: &str) -> Option<(String, SpeechModelState)> {
    let parts: Vec<&str> = line.split(' ').collect();
    if parts.len() != 2 || speech_model(parts[0]).is_none() {
        return None;
    }
    let state = SpeechModelState::from_line(parts[1])?;
    Some((parts[0].to_string(), state))
}

/// Why `freefall speech-model remove` failed, or None when it removed the
/// model (exit status 0). The tool prints `error <reason>` and exits 1 when
/// files stay behind; without such a line the reason is a general one.
pub fn removal_error(succeeded: bool, output: &[String]) -> Option<String> {
    if succeeded {
        return None;
    }
    for line in output.iter().rev() {
        if line.starts_with("error ")
            && let Some(SpeechModelState::Failed(why)) = SpeechModelState::from_line(line)
            && !why.is_empty()
        {
            return Some(why);
        }
    }
    Some("The speech model could not be removed.".into())
}

/// Which `speech-model` command runs in the background.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum SpeechJob {
    /// Check every model on disk (`speech-model status`).
    Status,
    /// Download one model (`speech-model install <id>`).
    Install(String),
    /// Remove one model (`speech-model remove <id>`).
    Remove(String),
}

/// The on-device speech models as the setup page sees them: what is on
/// disk, what is downloading or being removed, and why a removal failed.
/// The same state machine as the macOS `SpeechInstall` and `SpeechModels`.
#[derive(Debug, Clone, PartialEq)]
pub struct SpeechModels {
    /// False when the brain cannot run on-device speech at all (its Python
    /// is not 3.12 or 3.13).
    pub available: bool,
    /// True when this brain lacks the `local-stt` extra: nothing can be
    /// downloaded into it.
    pub needs_runtime: bool,
    pub states: std::collections::HashMap<String, SpeechModelState>,
    /// The model being downloaded, if one is.
    pub working: Option<String>,
    /// The model being removed, if one is.
    pub removing: Option<String>,
    /// Why the last remove failed, by model.
    pub removal_errors: std::collections::HashMap<String, String>,
}

impl Default for SpeechModels {
    fn default() -> Self {
        SpeechModels {
            available: true,
            needs_runtime: false,
            states: std::collections::HashMap::new(),
            working: None,
            removing: None,
            removal_errors: std::collections::HashMap::new(),
        }
    }
}

impl SpeechModels {
    pub fn state(&self, id: &str) -> SpeechModelState {
        self.states.get(id).cloned().unwrap_or(SpeechModelState::Checking)
    }

    /// The model being downloaded or removed, if any.
    pub fn busy(&self) -> Option<&str> {
        self.working.as_deref().or(self.removing.as_deref())
    }

    /// A fresh status query starts: `needs-runtime` is read again.
    pub fn begin_status(&mut self) {
        self.needs_runtime = false;
    }

    /// One line of `speech-model status`.
    pub fn apply_status_line(&mut self, line: &str) {
        if line == "unavailable" {
            self.available = false;
            for m in LOCAL_SPEECH_MODELS {
                self.states.insert(m.id.to_string(), SpeechModelState::Unavailable);
            }
        } else if line == "needs-runtime" {
            self.needs_runtime = true;
        } else if let Some((id, state)) = speech_model_status(line) {
            self.available = true;
            // The model being downloaded keeps its progress.
            if self.working.as_deref() != Some(id.as_str()) {
                self.states.insert(id, state);
            }
        }
    }

    /// The status query ended. A command that could not run at all leaves
    /// on-device speech unavailable; otherwise every model it did not name
    /// is missing (never left checking forever).
    pub fn end_status(&mut self, ok: bool, lines: &[String]) {
        for line in lines {
            self.apply_status_line(line);
        }
        if !ok {
            self.available = false;
            return;
        }
        if !self.available || self.needs_runtime {
            return;
        }
        for m in LOCAL_SPEECH_MODELS {
            if matches!(
                self.state(m.id),
                SpeechModelState::Checking | SpeechModelState::Unavailable
            ) {
                self.states.insert(m.id.to_string(), SpeechModelState::Missing);
            }
        }
    }

    /// The user picked a model to download. Refused while another command
    /// runs, for an unknown model, or for one already here.
    pub fn begin_install(&mut self, id: &str) -> bool {
        if self.busy().is_some() || speech_model(id).is_none() || self.state(id) == SpeechModelState::Ready {
            return false;
        }
        self.working = Some(id.to_string());
        self.removal_errors.remove(id);
        self.states.insert(id.to_string(), SpeechModelState::Downloading(0.0));
        true
    }

    /// One line of `speech-model install` for the model being downloaded.
    /// Progress only goes forward.
    pub fn install_line(&mut self, line: &str) {
        let Some(id) = self.working.clone() else {
            return;
        };
        let Some(state) = SpeechModelState::from_line(line) else {
            return;
        };
        if let (SpeechModelState::Downloading(p), SpeechModelState::Downloading(before)) = (&state, self.state(&id))
            && *p < before
        {
            return;
        }
        self.states.insert(id, state);
    }

    /// The install command ended. Returns the model to use when it is
    /// ready; a download that stopped without `ready` is a failure, and a
    /// failed one says why.
    pub fn end_install(&mut self) -> Option<String> {
        let id = self.working.take()?;
        match self.state(&id) {
            SpeechModelState::Ready => Some(id),
            SpeechModelState::Failed(_) => None,
            _ => {
                self.states
                    .insert(id, SpeechModelState::Failed("The download stopped. Try again.".into()));
                None
            }
        }
    }

    /// The user picked a model to remove: only one already on disk, and
    /// while no other command runs.
    pub fn begin_remove(&mut self, id: &str) -> bool {
        if self.busy().is_some() || speech_model(id).is_none() || self.state(id) != SpeechModelState::Ready {
            return false;
        }
        self.removing = Some(id.to_string());
        self.removal_errors.remove(id);
        true
    }

    /// The remove command ended. When it removed the model it is missing;
    /// otherwise the reason is kept for its row and the status is read again.
    pub fn end_remove(&mut self, ok: bool, output: &[String]) -> Option<(String, String)> {
        let id = self.removing.take()?;
        match removal_error(ok, output) {
            Some(why) => {
                self.removal_errors.insert(id.clone(), why.clone());
                Some((id, why))
            }
            None => {
                self.removal_errors.remove(&id);
                if self.working.as_deref() != Some(id.as_str()) {
                    self.states.insert(id.clone(), SpeechModelState::Missing);
                }
                None
            }
        }
    }

    /// Cancel the download or removal in flight: nothing half-downloaded
    /// counts, and the model is missing again (a removal leaves the row as
    /// the status last read it).
    pub fn cancel(&mut self) -> Option<SpeechJob> {
        if let Some(id) = self.working.take() {
            self.states.insert(id.clone(), SpeechModelState::Missing);
            return Some(SpeechJob::Install(id));
        }
        if let Some(id) = self.removing.take() {
            return Some(SpeechJob::Remove(id));
        }
        None
    }

    /// The state the setup page reads: availability, the catalog with each
    /// model's state (and progress or error), what is downloading or being
    /// removed, and removal errors.
    pub fn snapshot_json(&self) -> Value {
        let models: Vec<Value> = LOCAL_SPEECH_MODELS
            .iter()
            .map(|m| {
                let state = self.state(m.id);
                let mut item = json!({
                    "id": m.id,
                    "name": m.name,
                    "size": m.size,
                    "note": m.note,
                    "recommended": m.id == DEFAULT_SPEECH_MODEL,
                    "state": state.kind(),
                });
                if let Some(p) = state.progress() {
                    item["progress"] = json!((p * 100.0).round() / 100.0);
                }
                if let Some(why) = state.error() {
                    item["error"] = json!(why);
                }
                if let Some(why) = self.removal_errors.get(m.id) {
                    item["removalError"] = json!(why);
                }
                item
            })
            .collect();
        json!({
            "available": self.available,
            "needsRuntime": self.needs_runtime,
            "working": self.working,
            "removing": self.removing,
            "models": models,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn levels_match_the_macos_meter() {
        assert_eq!(audio_level(&[]), 0.0);
        assert_eq!(audio_level(&[0, 0, 0, 0]), 0.0);
        // Half scale (0x4000): -6.02 dBFS -> (50 - 6.02) / 50 = 0.8796.
        let half = 0x4000i16.to_le_bytes();
        let level = audio_level(&half);
        assert!((level - 0.8796).abs() < 0.001, "{level}");
        // Full scale is 1 (a hair under, since 32767 is not 32768), the
        // lowest sample clamps to 1, and a tiny sound is near 0.
        assert!((audio_level(&i16::MAX.to_le_bytes()) - 1.0).abs() < 1e-4);
        assert_eq!(audio_level(&i16::MIN.to_le_bytes()), 1.0);
        assert!(audio_level(&1i16.to_le_bytes()).abs() < 0.001);
        // Odd trailing bytes are ignored; an odd byte alone is silence.
        assert_eq!(audio_level(&[0, 0, 7]), 0.0);
        assert!(rms_dbfs(&[0, 0]).is_none());
        assert!((rms(&i16::MAX.to_le_bytes()) - 1.0).abs() < 1e-4);
    }

    #[test]
    fn start_errors_and_brain_errors_read_distinctly() {
        let lines: Vec<&str> = [
            AudioStartError::Permission,
            AudioStartError::NoMicrophone,
            AudioStartError::Unavailable,
        ]
        .iter()
        .map(|e| e.line())
        .collect();
        assert!(lines[0].contains("Microphone access is blocked"), "{lines:?}");
        assert!(lines[0].contains("microphone"), "{lines:?}");
        assert!(lines[1].contains("No microphone was found"), "{lines:?}");
        assert!(lines[2].contains("Microphone unavailable"), "{lines:?}");
        assert!(lines.iter().collect::<std::collections::BTreeSet<_>>().len() == 3);

        assert_eq!(
            classify_brain_error("audio_empty", "No audio: hold the talk keys"),
            Some(AudioProblem::Silence)
        );
        assert_eq!(
            classify_brain_error("audio_busy", "Still transcribing, try again"),
            Some(AudioProblem::Busy)
        );
        assert_eq!(
            classify_brain_error("bad_event", "Invalid event or busy session"),
            Some(AudioProblem::BusyTask)
        );
        assert_eq!(
            classify_brain_error("audio", "No speech heard"),
            Some(AudioProblem::Silence)
        );
        assert_eq!(
            classify_brain_error("audio", "Voice needs an API key for OpenAI. You can still type."),
            Some(AudioProblem::MissingKey)
        );
        assert_eq!(
            classify_brain_error(
                "audio",
                "That was 130 s of speech; OpenAI transcribes at most 120 s at a time."
            ),
            Some(AudioProblem::TooLong)
        );
        assert_eq!(
            classify_brain_error("audio", "The speech model parakeet:v3 is not downloaded."),
            Some(AudioProblem::LocalSpeech)
        );
        assert_eq!(
            classify_brain_error("audio", "no local speech-to-text server answers at 127.0.0.1:8178"),
            Some(AudioProblem::LocalSpeech)
        );
        assert_eq!(
            classify_brain_error("audio", "Cannot transcribe or start task"),
            Some(AudioProblem::TranscriptionFailed)
        );
        assert_eq!(
            classify_brain_error("audio", "Permission denied for the microphone"),
            Some(AudioProblem::MissingPermission)
        );
        assert_eq!(classify_brain_error("insert", "could not type"), None);
        assert_eq!(classify_brain_error("bad_event", "Invalid event"), None);

        // The lines told apart: silence, busy, busy task and permission
        // never become each other, and general failures keep the brain's words.
        let silence = audio_line(AudioProblem::Silence, "No speech heard");
        let busy = audio_line(AudioProblem::Busy, "Still transcribing, try again");
        let task = audio_line(AudioProblem::BusyTask, "Invalid event or busy session");
        let permission = audio_line(AudioProblem::MissingPermission, "");
        let failed = audio_line(AudioProblem::TranscriptionFailed, "Cannot transcribe or start task");
        let fallback = audio_line(AudioProblem::TranscriptionFailed, "");
        assert!(silence.contains("No speech heard") && silence.contains("Hold to talk"));
        assert!(busy.contains("Still transcribing"));
        assert!(task.contains("Press Stop first"));
        assert!(permission.contains("Microphone access is blocked"));
        assert_eq!(failed, "Cannot transcribe or start task");
        assert!(fallback.contains("Could not transcribe your speech"));
        assert!(audio_line(AudioProblem::Other, "").contains("Could not transcribe or start the task"));
        let all = [silence, busy, task, permission, failed, fallback];
        assert_eq!(all.iter().collect::<std::collections::BTreeSet<_>>().len(), 6);
    }

    #[test]
    fn the_catalog_is_the_macos_one() {
        let ids: Vec<&str> = LOCAL_SPEECH_MODELS.iter().map(|m| m.id).collect();
        assert_eq!(
            ids,
            ["parakeet:v3", "canary:180m-flash", "whisper:small", "whisper:turbo"]
        );
        assert_eq!(speech_model(DEFAULT_SPEECH_MODEL).unwrap().name, "Parakeet v3");
        assert_eq!(speech_model("parakeet:v3").unwrap().size, "670 MB");
        assert!(speech_model("whisper:large").is_none());
        assert!(voice_stays_local("whisper-local"));
        assert!(voice_stays_local("parakeet:v3") && voice_stays_local("canary:180m-flash"));
        assert!(voice_stays_local(" whisper:small "));
        assert!(!voice_stays_local("openai:gpt-4o-mini-transcribe"));
        assert!(!voice_stays_local("") && !voice_stays_local("whisper:large"));
        assert_eq!(CLOUD_VOICES.len(), 9);
        assert!(CLOUD_VOICES.contains(&"alloy") && CLOUD_VOICES.contains(&"shimmer"));
        assert!(speech_model("parakeet:v3").unwrap().note.starts_with("Recommended"));
    }

    #[test]
    fn status_lines_parse_and_models_round_trip() {
        assert_eq!(SpeechModelState::from_line("missing"), Some(SpeechModelState::Missing));
        assert_eq!(SpeechModelState::from_line("ready"), Some(SpeechModelState::Ready));
        assert_eq!(
            SpeechModelState::from_line("unavailable"),
            Some(SpeechModelState::Unavailable)
        );
        assert_eq!(
            SpeechModelState::from_line("progress 0.84"),
            Some(SpeechModelState::Downloading(0.84))
        );
        assert_eq!(
            SpeechModelState::from_line("progress 7"),
            Some(SpeechModelState::Downloading(1.0))
        );
        assert_eq!(
            SpeechModelState::from_line("error Download failed"),
            Some(SpeechModelState::Failed("Download failed".into()))
        );
        assert_eq!(
            SpeechModelState::from_line("error"),
            Some(SpeechModelState::Failed(
                "The speech model could not be installed.".into()
            ))
        );
        assert_eq!(SpeechModelState::from_line("progress x"), None);
        assert_eq!(SpeechModelState::from_line("parakeet:v3 missing"), None);
        assert_eq!(
            speech_model_status("parakeet:v3 ready"),
            Some(("parakeet:v3".into(), SpeechModelState::Ready))
        );
        assert_eq!(
            speech_model_status("parakeet:v3 missing"),
            Some(("parakeet:v3".into(), SpeechModelState::Missing))
        );
        assert_eq!(speech_model_status("nope:v1 ready"), None);
        assert_eq!(speech_model_status("progress 0.5"), None);
        assert_eq!(speech_model_status("parakeet:v3  ready"), None);

        let models = SpeechModels::default();
        let snap = models.snapshot_json();
        assert_eq!(snap["available"], json!(true));
        assert_eq!(snap["needsRuntime"], json!(false));
        assert_eq!(snap["working"], Value::Null);
        assert_eq!(snap["models"][0]["state"], json!("checking"));
        assert_eq!(snap["models"][0]["recommended"], json!(true));
        assert_eq!(snap["models"][1]["recommended"], json!(false));
        assert!(snap["models"][0].get("progress").is_none());

        // Removal errors: the tool's own line, else a general one; none on success.
        assert_eq!(removal_error(true, &["error something".to_string()]), None);
        assert_eq!(
            removal_error(false, &["error Cannot remove the speech model: denied".to_string()]),
            Some("Cannot remove the speech model: denied".into())
        );
        assert_eq!(
            removal_error(false, &[]),
            Some("The speech model could not be removed.".into())
        );
    }

    #[test]
    fn the_installer_downloads_checks_and_removes_one_model_at_a_time() {
        let mut s = SpeechModels::default();
        // A status query lists what is on disk; missing lines become missing.
        s.begin_status();
        s.end_status(
            true,
            &[
                "parakeet:v3 ready".into(),
                "canary:180m-flash missing".into(),
                "whisper:small missing".into(),
                "whisper:turbo missing".into(),
            ],
        );
        assert_eq!(s.state("parakeet:v3"), SpeechModelState::Ready);
        assert_eq!(s.state("whisper:small"), SpeechModelState::Missing);
        assert!(!s.needs_runtime && s.available);

        // Download Whisper Small: progress moves forward, a late lower progress
        // is ignored, and ready hands the model back.
        assert!(s.begin_install("whisper:small"));
        assert!(!s.begin_install("parakeet:v3"), "one download at a time");
        assert!(!s.begin_install("nope:v1"));
        assert!(!s.begin_install("parakeet:v3"), "already downloaded");
        assert_eq!(s.busy(), Some("whisper:small"));
        s.install_line("progress 0.42");
        s.install_line("progress 0.40");
        assert_eq!(s.state("whisper:small"), SpeechModelState::Downloading(0.42));
        let snap = s.snapshot_json();
        assert_eq!(snap["working"], json!("whisper:small"));
        assert_eq!(snap["models"][2]["state"], json!("downloading"));
        assert_eq!(snap["models"][2]["progress"], json!(0.42));
        s.install_line("ready");
        assert_eq!(s.end_install(), Some("whisper:small".into()));
        assert_eq!(s.state("whisper:small"), SpeechModelState::Ready);
        assert_eq!(s.busy(), None);

        // A download that stops before ready is a failure; one that says
        // why keeps the why; a failed one is not handed back.
        assert!(s.begin_install("whisper:turbo"));
        s.install_line("progress 0.3");
        assert_eq!(s.end_install(), None);
        assert_eq!(
            s.state("whisper:turbo"),
            SpeechModelState::Failed("The download stopped. Try again.".into())
        );
        assert_eq!(
            s.snapshot_json()["models"][3]["error"],
            json!("The download stopped. Try again.")
        );

        // Adding the download again works, and an error line keeps its reason.
        assert!(s.begin_install("whisper:turbo"));
        s.install_line("error Download failed (ConnectError). Check your connection and try again.");
        assert_eq!(s.end_install(), None);
        assert_eq!(
            s.state("whisper:turbo").error(),
            Some("Download failed (ConnectError). Check your connection and try again.")
        );

        // Cancel drops the download and the model is missing again.
        assert!(s.begin_install("canary:180m-flash"));
        s.install_line("progress 0.2");
        assert_eq!(s.cancel(), Some(SpeechJob::Install("canary:180m-flash".into())));
        assert_eq!(s.state("canary:180m-flash"), SpeechModelState::Missing);
        assert_eq!(s.busy(), None);

        // Remove: only a downloaded model; success makes it missing, failure
        // keeps why for its row.
        assert!(!s.begin_remove("whisper:turbo"));
        assert!(s.begin_remove("whisper:small"));
        assert!(!s.begin_remove("parakeet:v3"), "one command at a time");
        assert_eq!(s.busy(), Some("whisper:small"));
        assert_eq!(s.end_remove(true, &["missing".into()]), None);
        assert_eq!(s.state("whisper:small"), SpeechModelState::Missing);
        assert!(s.begin_remove("parakeet:v3"));
        let failed = s.end_remove(false, &["error Cannot remove the speech model: access denied".into()]);
        assert_eq!(
            failed,
            Some((
                "parakeet:v3".into(),
                "Cannot remove the speech model: access denied".into()
            ))
        );
        assert_eq!(s.state("parakeet:v3"), SpeechModelState::Ready);
        assert_eq!(
            s.snapshot_json()["models"][0]["removalError"],
            json!("Cannot remove the speech model: access denied")
        );
    }

    #[test]
    fn unavailable_and_missing_runtime_show_as_such() {
        let mut s = SpeechModels::default();
        s.end_status(true, &["unavailable".into()]);
        assert!(!s.available);
        assert_eq!(s.snapshot_json()["models"][0]["state"], json!("unavailable"));
        // A later status that lists models means on-device speech works.
        s.end_status(true, &["parakeet:v3 missing".into()]);
        assert!(s.available);
        assert_eq!(s.state("parakeet:v3"), SpeechModelState::Missing);
        assert_eq!(
            s.state("whisper:turbo"),
            SpeechModelState::Missing,
            "unnamed models are missing"
        );

        let mut s = SpeechModels::default();
        s.end_status(true, &["needs-runtime".into(), "parakeet:v3 missing".into()]);
        assert!(s.available && s.needs_runtime);
        assert!(s.snapshot_json()["needsRuntime"] == json!(true));
        s.begin_status();
        s.end_status(true, &["parakeet:v3 ready".into()]);
        assert!(!s.needs_runtime && s.available);
        assert_eq!(s.state("parakeet:v3"), SpeechModelState::Ready);
    }
}
