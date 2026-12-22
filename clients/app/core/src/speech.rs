//! Spoken replies. Off by default (answers are written on screen); when on,
//! what the agent says is read aloud, and Esc twice, Stop or the talk key
//! stops it at once. The engine sits behind a trait: a fake for tests,
//! `spd-say` (speech-dispatcher) on Linux, WinRT speech through the `tts`
//! crate on Windows.

use std::process::{Command, Stdio};
use std::sync::{Arc, Mutex};

pub const MAX_SPOKEN_CHARS: usize = 1000;

pub trait Speaker: Send {
    /// Read `text` aloud, replacing anything being spoken. `rate` is 0.1 to 1.0 (0.5 = normal).
    fn speak(&mut self, text: &str, rate: f64) -> Result<(), String>;
    /// Stop at once. Safe to repeat.
    fn stop(&mut self);
}

/// What may be spoken: one plain line, control characters and URLs left out, capped.
pub fn speakable(text: &str) -> Option<String> {
    let words: Vec<&str> = text
        .split_whitespace()
        .filter(|w| !(w.starts_with("http://") || w.starts_with("https://")))
        .collect();
    let line: String = words
        .join(" ")
        .chars()
        .filter(|c| !c.is_control())
        .take(MAX_SPOKEN_CHARS)
        .collect();
    let line = line.trim().to_string();
    (!line.is_empty()).then_some(line)
}

/// Records what it was asked to say.
#[derive(Clone, Default)]
pub struct FakeSpeaker {
    pub said: Arc<Mutex<Vec<(String, f64)>>>,
    pub stops: Arc<Mutex<usize>>,
}

impl Speaker for FakeSpeaker {
    fn speak(&mut self, text: &str, rate: f64) -> Result<(), String> {
        self.said.lock().unwrap().push((text.to_string(), rate));
        Ok(())
    }
    fn stop(&mut self) {
        *self.stops.lock().unwrap() += 1;
    }
}

/// A program that speaks its last argument: `spd-say`. The text always comes
/// after `--`, so it can never be read as an option.
pub struct CommandSpeaker {
    program: String,
    stop_args: Vec<String>,
}

impl CommandSpeaker {
    pub fn spd_say() -> Self {
        CommandSpeaker {
            program: "spd-say".into(),
            stop_args: vec!["-S".into()],
        }
    }
    pub fn with_program(program: &str, stop_args: &[&str]) -> Self {
        CommandSpeaker {
            program: program.into(),
            stop_args: stop_args.iter().map(|s| s.to_string()).collect(),
        }
    }
}

impl Speaker for CommandSpeaker {
    fn speak(&mut self, text: &str, rate: f64) -> Result<(), String> {
        self.stop();
        // spd-say rate is -100..100; 0.5 is normal.
        let r = (((rate.clamp(0.1, 1.0) - 0.5) * 200.0).round() as i32).to_string();
        Command::new(&self.program)
            .args(["-r", &r, "--", text])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()
            .map(|_| ())
            .map_err(|e| format!("cannot speak with {}: {e}", self.program))
    }
    fn stop(&mut self) {
        let _ = Command::new(&self.program)
            .args(&self.stop_args)
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status();
    }
}

/// The platform's speaker.
pub fn system_speaker() -> Box<dyn Speaker> {
    #[cfg(windows)]
    {
        Box::new(winrt::WinSpeaker::new())
    }
    #[cfg(not(windows))]
    {
        Box::new(CommandSpeaker::spd_say())
    }
}

/// Windows (WinRT speech through `tts`). Unverified: type-checked from Linux only.
#[cfg(windows)]
mod winrt {
    use super::Speaker;

    pub struct WinSpeaker(Option<tts::Tts>);

    impl WinSpeaker {
        pub fn new() -> Self {
            WinSpeaker(tts::Tts::default().ok())
        }
    }

    impl Speaker for WinSpeaker {
        fn speak(&mut self, text: &str, rate: f64) -> Result<(), String> {
            let t = self.0.as_mut().ok_or("no speech engine")?;
            let (min, max, normal) = (t.min_rate(), t.max_rate(), t.normal_rate());
            let r = rate.clamp(0.1, 1.0) as f32;
            // 0.5 is normal; below and above scale toward the engine's limits.
            let target = if r <= 0.5 {
                min + (normal - min) * (r / 0.5)
            } else {
                normal + (max - normal) * ((r - 0.5) / 0.5)
            };
            let _ = t.set_rate(target);
            t.speak(text, true).map(|_| ()).map_err(|e| e.to_string())
        }
        fn stop(&mut self) {
            if let Some(t) = self.0.as_mut() {
                let _ = t.stop();
            }
        }
    }
}

/// Reads the agent's replies aloud when turned on; the bridge calls `said`
/// and `stop` through its event sink.
pub struct Voice {
    speaker: Mutex<Box<dyn Speaker>>,
}

impl Voice {
    pub fn new(speaker: Box<dyn Speaker>) -> Self {
        Voice {
            speaker: Mutex::new(speaker),
        }
    }
    /// Speak `text` if `on`. Returns an error line to show, never a panic.
    pub fn said(&self, on: bool, rate: f64, text: &str) -> Result<(), String> {
        if !on {
            return Ok(());
        }
        match speakable(text) {
            Some(t) => self.speaker.lock().unwrap().speak(&t, rate),
            None => Ok(()),
        }
    }
    pub fn stop(&self) {
        self.speaker.lock().unwrap().stop();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_plain_text_is_spoken() {
        assert_eq!(
            speakable("  Opened\nthe   settings \u{7}  ").as_deref(),
            Some("Opened the settings")
        );
        assert_eq!(speakable("see https://example.com/x now").as_deref(), Some("see now"));
        assert_eq!(speakable("   \n"), None);
        assert_eq!(speakable(&"a".repeat(5000)).unwrap().chars().count(), MAX_SPOKEN_CHARS);
    }

    #[test]
    fn nothing_is_spoken_while_voice_is_off() {
        let fake = FakeSpeaker::default();
        let v = Voice::new(Box::new(fake.clone()));
        v.said(false, 0.5, "hello").unwrap();
        assert!(fake.said.lock().unwrap().is_empty());
        v.said(true, 0.7, "hello").unwrap();
        assert_eq!(fake.said.lock().unwrap().as_slice(), [("hello".to_string(), 0.7)]);
        v.stop();
        assert_eq!(*fake.stops.lock().unwrap(), 1);
    }

    #[cfg(unix)]
    #[test]
    fn the_text_goes_after_the_double_dash_so_it_is_never_an_option() {
        let dir = std::env::temp_dir().join(format!("ff-speak-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let log = dir.join("args");
        let script = dir.join("fake-spd");
        std::fs::write(
            &script,
            format!(
                "#!/bin/sh\nfor a in \"$@\"; do printf '%s\\n' \"$a\" >> '{}'; done\n",
                log.display()
            ),
        )
        .unwrap();
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(&script, std::fs::Permissions::from_mode(0o755)).unwrap();
        let mut s = CommandSpeaker::with_program(script.to_str().unwrap(), &["-S"]);
        s.speak("--help; rm -rf /", 1.0).unwrap();
        let end = std::time::Instant::now() + std::time::Duration::from_secs(5);
        while !std::fs::read_to_string(&log)
            .map(|t| t.contains("rm -rf"))
            .unwrap_or(false)
        {
            assert!(std::time::Instant::now() < end, "never ran");
            std::thread::sleep(std::time::Duration::from_millis(20));
        }
        let args: Vec<String> = std::fs::read_to_string(&log)
            .unwrap()
            .lines()
            .map(String::from)
            .collect();
        let i = args.iter().position(|a| a == "--").unwrap();
        assert_eq!(args[i + 1], "--help; rm -rf /");
        assert!(args.contains(&"-r".to_string()) && args.contains(&"100".to_string()));
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn a_missing_engine_is_an_error_line_not_a_panic() {
        let mut s = CommandSpeaker::with_program("freefall-no-such-tts", &[]);
        assert!(s.speak("hi", 0.5).unwrap_err().contains("freefall-no-such-tts"));
    }
}
