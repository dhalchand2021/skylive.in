//! The microphone for `--voice`: the default input through PipeWire's
//! `pw-record`, or PulseAudio's `parecord` (also served by pipewire-pulse),
//! as a child process writing raw PCM16 to a pipe.
//!
//! A child process instead of libpipewire: it works in every build (the
//! `pipewire` feature needs libpipewire and clang at build time and is off
//! by default), adds no dependency, and the sound server resamples to 24 kHz
//! mono itself. Nothing records until the runner starts the mic, and
//! stopping kills the child, which closes the stream.
//!
//! The user ends the recording with Enter (or by closing stdin);
//! Esc twice goes through the session's stop monitor as for every task.

use std::io::{BufRead, Read};
use std::path::Path;
use std::process::{Child, Command, Stdio};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{Receiver, RecvTimeoutError, sync_channel};
use std::time::Duration;

use freefall_client_core::audio::{self, Mic, MicFormat, Pcm};
use freefall_client_core::runner::Voice;

/// The capture tools, in order of preference, with the arguments that make
/// them write 24 kHz mono s16le to stdout in 40 ms blocks.
pub const TOOLS: [(&str, &[&str]); 2] = [
    (
        "pw-record",
        &[
            "--rate",
            "24000",
            "--channels",
            "1",
            "--format",
            "s16",
            "--latency",
            "40ms",
            "--raw",
            "-",
        ],
    ),
    (
        "parecord",
        &[
            "--raw",
            "--format=s16le",
            "--rate=24000",
            "--channels=1",
            "--latency-msec=40",
        ],
    ),
];

/// The first tool `exists` finds, with its arguments.
pub fn pick_tool(exists: &dyn Fn(&str) -> bool) -> Option<(&'static str, Vec<String>)> {
    TOOLS
        .iter()
        .find(|(name, _)| exists(name))
        .map(|(name, args)| (*name, args.iter().map(|a| a.to_string()).collect()))
}

/// Whether `name` is an executable file in one of `path`'s directories.
pub fn on_path(name: &str, path: Option<&str>) -> bool {
    use std::os::unix::fs::PermissionsExt;
    path.unwrap_or_default()
        .split(':')
        .filter(|d| !d.is_empty())
        .map(|d| Path::new(d).join(name))
        .any(|p| {
            p.metadata()
                .is_ok_and(|m| m.is_file() && m.permissions().mode() & 0o111 != 0)
        })
}

/// Raw little-endian bytes to samples. A read can end inside a sample: the
/// odd byte waits for the next read.
#[derive(Debug, Default)]
pub struct S16le {
    odd: Option<u8>,
}

impl S16le {
    pub fn push(&mut self, bytes: &[u8]) -> Vec<i16> {
        let mut out = Vec::with_capacity(bytes.len() / 2 + 1);
        let mut rest = bytes;
        if let (Some(lo), Some((&hi, tail))) = (self.odd, rest.split_first()) {
            out.push(i16::from_le_bytes([lo, hi]));
            self.odd = None;
            rest = tail;
        }
        let pairs = rest.chunks_exact(2);
        if let [b] = pairs.remainder() {
            self.odd = Some(*b);
        }
        out.extend(pairs.map(|p| i16::from_le_bytes([p[0], p[1]])));
        out
    }
}

/// A capture command writing 24 kHz mono s16le to stdout.
pub struct CommandMic {
    program: String,
    args: Vec<String>,
    child: Option<Child>,
    data: Option<Receiver<Vec<u8>>>,
    stderr: Option<std::thread::JoinHandle<String>>,
    decoder: S16le,
    got_audio: bool,
}

impl CommandMic {
    pub fn new(program: &str, args: Vec<String>) -> Self {
        CommandMic {
            program: program.into(),
            args,
            child: None,
            data: None,
            stderr: None,
            decoder: S16le::default(),
            got_audio: false,
        }
    }

    /// `pw-record`, else `parecord`, from PATH.
    pub fn detect() -> Result<Self, String> {
        let path = std::env::var("PATH").ok();
        let (program, args) = pick_tool(&|name| on_path(name, path.as_deref()))
            .ok_or("--voice records with pw-record (PipeWire) or parecord (PulseAudio); neither is installed")?;
        Ok(CommandMic::new(program, args))
    }

    pub fn program(&self) -> &str {
        &self.program
    }

    /// The child's exit, with the last line it wrote to stderr when it failed.
    fn ended(&mut self) -> Result<Option<Pcm>, String> {
        let status = self
            .child
            .as_mut()
            .map(|c| c.wait())
            .transpose()
            .map_err(|e| e.to_string())?;
        let said = self.stderr.take().and_then(|h| h.join().ok()).unwrap_or_default();
        self.child = None;
        self.data = None;
        match status {
            Some(s) if !s.success() && !self.got_audio => {
                let why = said.lines().rev().find(|l| !l.trim().is_empty()).unwrap_or("no output");
                Err(format!("{} failed ({s}): {}", self.program, why.trim()))
            }
            _ => Ok(None),
        }
    }
}

impl Mic for CommandMic {
    fn start(&mut self) -> Result<MicFormat, String> {
        if self.child.is_some() {
            return Err("the microphone is already recording".into());
        }
        let mut child = Command::new(&self.program)
            .args(&self.args)
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .map_err(|e| format!("cannot start {}: {e}", self.program))?;
        let mut stdout = child.stdout.take().ok_or("no stdout")?;
        let stderr = child.stderr.take().ok_or("no stderr")?;
        let (tx, rx) = sync_channel(8);
        std::thread::spawn(move || {
            let mut buf = vec![0u8; 8192];
            while let Ok(n) = stdout.read(&mut buf) {
                if n == 0 || tx.send(buf[..n].to_vec()).is_err() {
                    break;
                }
            }
        });
        self.stderr = Some(std::thread::spawn(move || {
            let mut said = String::new();
            let _ = stderr.take(4096).read_to_string(&mut said);
            said
        }));
        self.child = Some(child);
        self.data = Some(rx);
        self.decoder = S16le::default();
        self.got_audio = false;
        Ok(MicFormat {
            rate: audio::RATE,
            channels: 1,
        })
    }

    fn read(&mut self, timeout: Duration) -> Result<Option<Pcm>, String> {
        let rx = self.data.as_ref().ok_or("the microphone is not recording")?;
        let bytes = match rx.recv_timeout(timeout) {
            Ok(b) => b,
            Err(RecvTimeoutError::Timeout) => return Ok(Some(Pcm::I16(Vec::new()))),
            Err(RecvTimeoutError::Disconnected) => return self.ended(),
        };
        self.got_audio |= !bytes.is_empty();
        Ok(Some(Pcm::I16(self.decoder.push(&bytes))))
    }

    fn stop(&mut self) {
        if let Some(mut child) = self.child.take() {
            let _ = child.kill();
            let _ = child.wait();
        }
        self.data = None;
        self.stderr = None;
    }
}

impl Drop for CommandMic {
    fn drop(&mut self) {
        self.stop();
    }
}

/// True once the user pressed Enter or closed stdin, read on a thread so the
/// recording never waits for the terminal.
pub fn enter_pressed() -> Box<dyn FnMut() -> bool> {
    let done = Arc::new(AtomicBool::new(false));
    let flag = done.clone();
    std::thread::spawn(move || {
        let mut line = String::new();
        let _ = std::io::stdin().lock().read_line(&mut line);
        flag.store(true, Ordering::SeqCst);
    });
    Box::new(move || done.load(Ordering::SeqCst))
}

/// The `--voice` hooks of a real run: the detected capture tool, ended by Enter.
pub fn voice() -> Result<Voice, String> {
    let mic = CommandMic::detect()?;
    let prompt = format!(
        "{} on the default input. Press Enter to send or Ctrl+C to quit",
        mic.program()
    );
    Ok(Voice {
        mic: Box::new(mic),
        // Wait until consent has finished reading stdin. An eager reader
        // here could take the response intended for the disclosure.
        done: {
            let mut pressed = None;
            Box::new(move || pressed.get_or_insert_with(enter_pressed)())
        },
        prompt,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pipewire_first_then_pulseaudio() {
        let (name, args) = pick_tool(&|_| true).unwrap();
        assert_eq!(name, "pw-record");
        assert!(args.windows(2).any(|w| w == ["--rate", "24000"]));
        assert!(args.windows(2).any(|w| w == ["--channels", "1"]));
        assert_eq!(args.last().map(String::as_str), Some("-"), "raw PCM to stdout");
        let (name, args) = pick_tool(&|n| n == "parecord").unwrap();
        assert_eq!(name, "parecord");
        assert!(args.contains(&"--format=s16le".to_string()) && args.contains(&"--rate=24000".to_string()));
        assert!(pick_tool(&|_| false).is_none());
        assert!(on_path("sh", Some("/nonexistent:/bin:/usr/bin")));
        assert!(!on_path("sh", Some("")) && !on_path("sh", None));
    }

    #[test]
    fn bytes_split_inside_a_sample_decode_the_same() {
        let samples: Vec<i16> = vec![0, 1, -1, i16::MAX, i16::MIN, 0x1234];
        let bytes = audio::little_endian(&samples);
        let mut d = S16le::default();
        let mut out = d.push(&bytes[..3]);
        out.extend(d.push(&bytes[3..4]));
        out.extend(d.push(&[]));
        out.extend(d.push(&bytes[4..9]));
        out.extend(d.push(&bytes[9..]));
        assert_eq!(out, samples);
    }

    /// A stand-in for pw-record: a shell writing known PCM to stdout.
    #[test]
    fn a_capture_command_streams_its_pcm_and_ends() {
        let samples: Vec<i16> = (0..4800).map(|i| (i % 200 - 100) as i16).collect();
        let dir = std::env::temp_dir().join(format!("freefall-mic-test-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let file = dir.join("tone.raw");
        std::fs::write(&file, audio::little_endian(&samples)).unwrap();
        let mut mic = CommandMic::new("cat", vec![file.to_string_lossy().into_owned()]);
        assert_eq!(
            mic.start().unwrap(),
            MicFormat {
                rate: 24_000,
                channels: 1
            }
        );
        let mut got = Vec::new();
        loop {
            match mic.read(Duration::from_secs(2)).unwrap() {
                Some(Pcm::I16(s)) => got.extend(s),
                Some(Pcm::F32(_)) => unreachable!(),
                None => break,
            }
        }
        assert_eq!(got, samples);
        mic.stop();
        std::fs::remove_dir_all(&dir).unwrap();

        // A tool that fails before any audio reports why.
        let mut broken = CommandMic::new("sh", vec!["-c".into(), "echo 'no such source' >&2; exit 3".into()]);
        broken.start().unwrap();
        let err = loop {
            match broken.read(Duration::from_secs(2)) {
                Ok(Some(_)) => continue,
                Ok(None) => panic!("a failure is an error"),
                Err(e) => break e,
            }
        };
        assert!(err.contains("no such source") && err.contains("sh failed"), "{err}");
        assert!(CommandMic::new("freefall-no-such-tool", Vec::new()).start().is_err());
    }

    #[test]
    fn stop_ends_a_recording_that_would_run_forever() {
        let mut mic = CommandMic::new(
            "sh",
            vec!["-c".into(), "while :; do printf '\\0\\0'; sleep 0.01; done".into()],
        );
        mic.start().unwrap();
        assert!(matches!(mic.read(Duration::from_secs(2)).unwrap(), Some(Pcm::I16(_))));
        mic.stop();
        assert!(mic.read(Duration::ZERO).is_err(), "not recording after stop");
        mic.stop(); // twice is fine
    }
}
