//! Custom speech vocabulary store (`~/.freefall/custom_vocab.json`),
//! WAV helper for Settings > Voice mic tests ("试音"), and mic-test state
//! machine (100% OS-neutral so everything compiles and tests on any OS).

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

pub const MAX_VOCAB_ENTRIES: usize = 256;
pub const MAX_VOCAB_CHARS: usize = 80;
pub const VOCAB_FILENAME: &str = "custom_vocab.json";

/// Live state of the Settings > Voice "Test microphone" ("试音") check.
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub enum MicTestState {
    #[default]
    Idle,
    /// Recording microphone audio into RAM (up to ~6 seconds; click again to stop early).
    Recording,
    /// Running transcribe-only `freefall speech-model transcribe` (zero desktop actions).
    Transcribing,
    /// Transcription completed cleanly with heard text and elapsed milliseconds.
    Heard { text: String, ms: u32 },
    /// Recording contained silence or filtered ASR noise (`empty`, `hallucination`, `repetition`).
    Ignored { reason: String, ms: u32 },
    /// Recording or speech engine failed.
    Failed(String),
}

impl MicTestState {
    pub fn is_recording(&self) -> bool {
        matches!(self, MicTestState::Recording)
    }

    pub fn is_busy(&self) -> bool {
        matches!(self, MicTestState::Recording | MicTestState::Transcribing)
    }

    /// Last heard transcript text (available to pre-fill the Custom vocabulary "Spoken" field).
    pub fn last_heard(&self) -> Option<&str> {
        match self {
            MicTestState::Heard { text, .. } if !text.trim().is_empty() => Some(text.as_str()),
            _ => None,
        }
    }

    /// Parse lines emitted by `freefall speech-model transcribe --from <wav>`.
    pub fn parse_cli_output(stdout: &str, success: bool) -> MicTestState {
        Self::parse_cli_output_with_stderr(stdout, "", success)
    }

    /// Parse CLI output, falling back to the last non-empty `stderr` line when
    /// the subprocess exits non-zero without printing a structured `error ...` line.
    pub fn parse_cli_output_with_stderr(stdout: &str, stderr: &str, success: bool) -> MicTestState {
        let mut ms = 0u32;
        for line in stdout.lines() {
            let trimmed = line.trim();
            if let Some(rest) = trimmed.strip_prefix("ms ")
                && let Ok(n) = rest.trim().parse::<u32>()
            {
                ms = n;
            }
        }
        for line in stdout.lines() {
            let trimmed = line.trim();
            if let Some(rest) = trimmed.strip_prefix("text ") {
                let text = rest.trim();
                if !text.is_empty() {
                    return MicTestState::Heard {
                        text: text.to_string(),
                        ms,
                    };
                }
            } else if let Some(rest) = trimmed.strip_prefix("ignored ") {
                return MicTestState::Ignored {
                    reason: rest.trim().to_string(),
                    ms,
                };
            } else if let Some(rest) = trimmed.strip_prefix("error ") {
                return MicTestState::Failed(rest.trim().to_string());
            }
        }
        if success {
            MicTestState::Ignored {
                reason: "empty".into(),
                ms,
            }
        } else {
            let detail = stderr
                .lines()
                .rev()
                .map(str::trim)
                .find(|l| !l.is_empty() && !l.starts_with("Traceback"))
                .map(|l| l.chars().take(180).collect::<String>());
            match detail {
                Some(d) => MicTestState::Failed(format!("Microphone test failed: {d}")),
                None => MicTestState::Failed("Microphone test failed.".into()),
            }
        }
    }
}

/// Default brain data directory (`~/.freefall`, matching Python `Config.data_dir`).
pub fn brain_data_dir() -> PathBuf {
    if let Some(p) = std::env::var_os("FREEFALL_DATA_DIR").filter(|v| !v.is_empty()) {
        return PathBuf::from(p);
    }
    let home = std::env::var_os("USERPROFILE")
        .or_else(|| std::env::var_os("HOME"))
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("."));
    home.join(".freefall")
}

pub fn vocab_path(data_dir: &Path) -> PathBuf {
    data_dir.join(VOCAB_FILENAME)
}

fn clean_term(raw: &str) -> Option<String> {
    let collapsed: String = raw.split_whitespace().collect::<Vec<_>>().join(" ");
    if collapsed.is_empty() || collapsed.chars().count() > MAX_VOCAB_CHARS || collapsed.chars().any(char::is_control) {
        return None;
    }
    Some(collapsed)
}

/// Read `<data_dir>/custom_vocab.json` as sorted `(spoken, target)` pairs.
pub fn load_entries(data_dir: &Path) -> Vec<(String, String)> {
    let Ok(bytes) = std::fs::read(vocab_path(data_dir)) else {
        return Vec::new();
    };
    let Ok(map) = serde_json::from_slice::<BTreeMap<String, String>>(&bytes) else {
        return Vec::new();
    };
    let mut out = Vec::new();
    for (k, v) in map {
        if let (Some(ck), Some(cv)) = (clean_term(&k), clean_term(&v)) {
            out.push((ck, cv));
            if out.len() >= MAX_VOCAB_ENTRIES {
                break;
            }
        }
    }
    out
}

/// Persist `(spoken, target)` pairs atomically to `<data_dir>/custom_vocab.json`.
pub fn save_entries(data_dir: &Path, entries: &[(String, String)]) -> Result<(), String> {
    let mut map = BTreeMap::new();
    for (k, v) in entries {
        if let (Some(ck), Some(cv)) = (clean_term(k), clean_term(v)) {
            map.insert(ck, cv);
            if map.len() >= MAX_VOCAB_ENTRIES {
                break;
            }
        }
    }
    let bytes = serde_json::to_vec_pretty(&map).map_err(|e| format!("encode vocab: {e}"))?;
    std::fs::create_dir_all(data_dir).map_err(|e| format!("create vocab dir: {e}"))?;
    let path = vocab_path(data_dir);
    let tmp = path.with_extension(format!("json.{}.tmp", std::process::id()));
    std::fs::write(&tmp, bytes).map_err(|e| format!("write vocab: {e}"))?;
    for attempt in 0..3 {
        if std::fs::rename(&tmp, &path).is_ok() {
            return Ok(());
        }
        if attempt == 2 {
            let _ = std::fs::remove_file(&path);
            if let Err(e) = std::fs::rename(&tmp, &path) {
                let _ = std::fs::remove_file(&tmp);
                return Err(format!("save vocab: {e}"));
            }
            return Ok(());
        }
        std::thread::sleep(std::time::Duration::from_millis(10));
    }
    Ok(())
}

/// Add or replace one `(spoken -> target)` rule in `<data_dir>/custom_vocab.json`.
pub fn add_entry(data_dir: &Path, spoken: &str, target: &str) -> Result<Vec<(String, String)>, String> {
    let Some(ck) = clean_term(spoken) else {
        return Err("Enter a spoken phrase.".into());
    };
    let Some(cv) = clean_term(target) else {
        return Err("Enter the target text.".into());
    };
    let mut entries = load_entries(data_dir);
    entries.retain(|(k, _)| !k.eq_ignore_ascii_case(&ck));
    entries.push((ck, cv));
    entries.sort_by(|a, b| a.0.cmp(&b.0));
    save_entries(data_dir, &entries)?;
    Ok(entries)
}

/// Remove one entry by index from `<data_dir>/custom_vocab.json`.
pub fn remove_entry(data_dir: &Path, idx: usize) -> Result<Vec<(String, String)>, String> {
    let mut entries = load_entries(data_dir);
    if idx < entries.len() {
        entries.remove(idx);
        save_entries(data_dir, &entries)?;
    }
    Ok(entries)
}

/// Encode mono 16-bit signed LE PCM bytes into a standard RIFF WAVE file.
pub fn encode_wav_pcm16_mono(pcm: &[u8], sample_rate: u32) -> Result<Vec<u8>, String> {
    if sample_rate == 0 {
        return Err("invalid sample rate".into());
    }
    let data_len = (pcm.len() - (pcm.len() % 2)) as u32;
    let riff_size = 36u32.checked_add(data_len).ok_or("audio recording too large")?;
    let byte_rate = sample_rate.checked_mul(2).ok_or("sample rate overflow")?;
    let mut wav = Vec::with_capacity(44 + data_len as usize);
    wav.extend_from_slice(b"RIFF");
    wav.extend_from_slice(&riff_size.to_le_bytes());
    wav.extend_from_slice(b"WAVE");
    wav.extend_from_slice(b"fmt ");
    wav.extend_from_slice(&16u32.to_le_bytes());
    wav.extend_from_slice(&1u16.to_le_bytes()); // PCM
    wav.extend_from_slice(&1u16.to_le_bytes()); // mono
    wav.extend_from_slice(&sample_rate.to_le_bytes());
    wav.extend_from_slice(&byte_rate.to_le_bytes());
    wav.extend_from_slice(&2u16.to_le_bytes()); // block align
    wav.extend_from_slice(&16u16.to_le_bytes()); // bits per sample
    wav.extend_from_slice(b"data");
    wav.extend_from_slice(&data_len.to_le_bytes());
    wav.extend_from_slice(&pcm[..data_len as usize]);
    Ok(wav)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn vocab_add_load_remove_round_trip() {
        let dir = std::env::temp_dir().join(format!("freefall-vocab-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        assert!(load_entries(&dir).is_empty());
        let list = add_entry(&dir, "  鹅捷浏览器 ", "Edge浏览器").unwrap();
        assert_eq!(list, vec![("鹅捷浏览器".into(), "Edge浏览器".into())]);
        let list = add_entry(&dir, "比利比利", "bilibili").unwrap();
        assert_eq!(list.len(), 2);
        let list = remove_entry(&dir, 0).unwrap();
        assert_eq!(list.len(), 1);
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn parses_mic_test_cli_output_and_encodes_wav() {
        assert_eq!(
            MicTestState::parse_cli_output("ms 142\ntext 打开记事本\n", true),
            MicTestState::Heard {
                text: "打开记事本".into(),
                ms: 142,
            }
        );
        assert_eq!(
            MicTestState::parse_cli_output("ms 35\nignored hallucination\n", true),
            MicTestState::Ignored {
                reason: "hallucination".into(),
                ms: 35,
            }
        );
        assert_eq!(
            MicTestState::parse_cli_output("error No key for OpenAI\n", false),
            MicTestState::Failed("No key for OpenAI".into())
        );
        assert_eq!(
            MicTestState::parse_cli_output_with_stderr(
                "",
                "Traceback (most recent call last):\nModuleNotFoundError: No module named 'onnx_asr'\n",
                false
            ),
            MicTestState::Failed("Microphone test failed: ModuleNotFoundError: No module named 'onnx_asr'".into())
        );

        let wav = encode_wav_pcm16_mono(&[1, 2, 3, 4, 5], 24_000).unwrap();
        assert_eq!(&wav[0..4], b"RIFF");
        assert_eq!(&wav[8..12], b"WAVE");
        assert_eq!(&wav[36..40], b"data");
        assert_eq!(u32::from_le_bytes(wav[40..44].try_into().unwrap()), 4);
        assert_eq!(wav.len(), 48);
    }
}
