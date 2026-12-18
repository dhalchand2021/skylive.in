//! Voice input: the microphone seam, and what turns its samples into the
//! brain's `audio_in` media frames.
//!
//! The brain takes push to talk as PCM16 at 24 kHz, mono, little endian
//! (`x-media` kind 2), then `input.audio.end`. A client plugs its OS capture
//! in as a [`Mic`] (PipeWire or PulseAudio on Linux, WASAPI on Windows) in
//! whatever rate, channel count and sample type the device gives;
//! [`Recorder`] downmixes, resamples and cuts it into 40 ms chunks, as the
//! macOS client's `PCMConverter` and `PCMChunker` do.

use std::time::Duration;

/// The brain's audio rate (`MediaKind::AudioIn`).
pub const RATE: u32 = 24_000;
/// One chunk on the wire: 40 ms, like the macOS client.
pub const CHUNK_MS: u32 = 40;
pub const CHUNK_SAMPLES: usize = (RATE * CHUNK_MS / 1000) as usize;
/// The longest recording the brain transcribes (`MAX_TALK_S` in the brain).
/// A recording stops here and is sent; past it the brain would drop it all.
pub const MAX_SECONDS: u32 = 120;
pub const MAX_SAMPLES: usize = (RATE * MAX_SECONDS) as usize;

/// What a microphone delivers: rate in Hz and interleaved channels.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct MicFormat {
    pub rate: u32,
    pub channels: u16,
}

/// Interleaved samples in the device's own type.
#[derive(Debug, Clone, PartialEq)]
pub enum Pcm {
    I16(Vec<i16>),
    /// -1.0..=1.0 (WASAPI's shared-mode default).
    F32(Vec<f32>),
}

impl Pcm {
    pub fn is_empty(&self) -> bool {
        match self {
            Pcm::I16(s) => s.is_empty(),
            Pcm::F32(s) => s.is_empty(),
        }
    }
}

/// One OS microphone. Nothing is recorded before `start`, and `stop` closes
/// the device; the runner calls it on every way out (sent, Esc twice, error).
pub trait Mic {
    /// Open the default input and start capturing.
    fn start(&mut self) -> Result<MicFormat, String>;
    /// The samples captured since the last call, waiting up to `timeout` for
    /// some (empty when none came). `Ok(None)`: the source ended (device gone,
    /// a file played out); what was read so far is still sent.
    fn read(&mut self, timeout: Duration) -> Result<Option<Pcm>, String>;
    /// Stop capturing and close the device. Safe to call more than once.
    fn stop(&mut self);
}

/// Any interleaved PCM to 24 kHz mono PCM16: channels averaged, then linear
/// resampling that carries its position across buffers, so a stream cut into
/// buffers of any size gives the same samples as one long buffer.
#[derive(Debug, Clone)]
pub struct PcmConverter {
    channels: usize,
    /// Input samples per output sample.
    step: f64,
    /// Position of the next output sample, counted from `last` (index 0).
    pos: f64,
    /// The last mono input sample of the previous buffer.
    last: Option<f32>,
    /// Samples of an incomplete multichannel frame at the end of a buffer.
    partial: Vec<f32>,
}

impl PcmConverter {
    pub fn new(from: MicFormat) -> Result<Self, String> {
        if from.rate == 0 || from.channels == 0 {
            return Err(format!(
                "unusable microphone format: {} Hz, {} channels",
                from.rate, from.channels
            ));
        }
        Ok(PcmConverter {
            channels: from.channels as usize,
            step: from.rate as f64 / RATE as f64,
            pos: 0.0,
            last: None,
            partial: Vec::new(),
        })
    }

    /// Converted samples for `pcm` (some may wait for the next buffer).
    pub fn convert(&mut self, pcm: &Pcm) -> Vec<i16> {
        // Work in i16 units so 16-bit input passes through unchanged.
        let samples: Vec<f32> = match pcm {
            Pcm::I16(s) => s.iter().map(|&v| v as f32).collect(),
            Pcm::F32(s) => s
                .iter()
                .map(|&v| if v.is_finite() { v * 32768.0 } else { 0.0 })
                .collect(),
        };
        let mono = self.downmix(&samples);
        self.resample(&mono)
    }

    fn downmix(&mut self, samples: &[f32]) -> Vec<f32> {
        if self.channels == 1 {
            return samples.to_vec();
        }
        self.partial.extend_from_slice(samples);
        let whole = self.partial.len() / self.channels * self.channels;
        let mono = self.partial[..whole]
            .chunks_exact(self.channels)
            .map(|frame| frame.iter().sum::<f32>() / self.channels as f32)
            .collect();
        self.partial.drain(..whole);
        mono
    }

    fn resample(&mut self, mono: &[f32]) -> Vec<i16> {
        let mut xs = Vec::with_capacity(mono.len() + 1);
        xs.extend(self.last);
        xs.extend_from_slice(mono);
        let Some(&tail) = xs.last() else {
            return Vec::new();
        };
        let end = (xs.len() - 1) as f64;
        let mut out = Vec::with_capacity((mono.len() as f64 / self.step) as usize + 1);
        while self.pos <= end {
            let j = self.pos as usize;
            let frac = (self.pos - j as f64) as f32;
            let a = xs[j];
            let b = xs.get(j + 1).copied().unwrap_or(a);
            out.push(to_i16(a + (b - a) * frac));
            self.pos += self.step;
        }
        self.pos -= end;
        self.last = Some(tail);
        out
    }
}

fn to_i16(v: f32) -> i16 {
    v.round().clamp(i16::MIN as f32, i16::MAX as f32) as i16
}

/// Collects samples and hands out 40 ms little-endian PCM16 chunks.
#[derive(Debug, Clone, Default)]
pub struct PcmChunker {
    pending: Vec<i16>,
}

impl PcmChunker {
    pub fn push(&mut self, samples: &[i16]) -> Vec<Vec<u8>> {
        self.pending.extend_from_slice(samples);
        let whole = self.pending.len() / CHUNK_SAMPLES * CHUNK_SAMPLES;
        let out = self.pending[..whole]
            .chunks_exact(CHUNK_SAMPLES)
            .map(little_endian)
            .collect();
        self.pending.drain(..whole);
        out
    }

    /// The last, shorter chunk; None when nothing is left.
    pub fn flush(&mut self) -> Option<Vec<u8>> {
        if self.pending.is_empty() {
            return None;
        }
        let tail = little_endian(&self.pending);
        self.pending.clear();
        Some(tail)
    }
}

pub fn little_endian(samples: &[i16]) -> Vec<u8> {
    samples.iter().flat_map(|s| s.to_le_bytes()).collect()
}

/// What one [`Recorder::read`] gave.
#[derive(Debug, Default, PartialEq)]
pub struct Read {
    /// Whole 40 ms chunks, ready to send.
    pub chunks: Vec<Vec<u8>>,
    /// The source ended or the recording reached [`MAX_SECONDS`]: stop and send.
    pub ended: bool,
    /// The recording reached [`MAX_SECONDS`].
    pub full: bool,
}

/// A started microphone with its converter and chunker. Stops the mic when
/// dropped, so an error or a panic never leaves it open.
pub struct Recorder {
    mic: Box<dyn Mic>,
    converter: PcmConverter,
    chunker: PcmChunker,
    samples: usize,
    stopped: bool,
}

impl Recorder {
    pub fn start(mut mic: Box<dyn Mic>) -> Result<Self, String> {
        let format = mic.start()?;
        let converter = match PcmConverter::new(format) {
            Ok(c) => c,
            Err(e) => {
                mic.stop();
                return Err(e);
            }
        };
        Ok(Recorder {
            mic,
            converter,
            chunker: PcmChunker::default(),
            samples: 0,
            stopped: false,
        })
    }

    /// 24 kHz samples recorded so far.
    pub fn samples(&self) -> usize {
        self.samples
    }

    pub fn read(&mut self, timeout: Duration) -> Result<Read, String> {
        let Some(pcm) = self.mic.read(timeout)? else {
            return Ok(Read {
                ended: true,
                ..Read::default()
            });
        };
        let mut samples = self.converter.convert(&pcm);
        let room = MAX_SAMPLES - self.samples;
        let full = samples.len() >= room;
        samples.truncate(room);
        self.samples += samples.len();
        Ok(Read {
            chunks: self.chunker.push(&samples),
            ended: full,
            full,
        })
    }

    /// Stop the microphone and return the last, shorter chunk.
    pub fn finish(&mut self) -> Option<Vec<u8>> {
        self.stop();
        self.chunker.flush()
    }

    fn stop(&mut self) {
        if !self.stopped {
            self.stopped = true;
            self.mic.stop();
        }
    }
}

impl Drop for Recorder {
    fn drop(&mut self) {
        self.stop();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn mono_24k_passes_through_unchanged() {
        let mut c = PcmConverter::new(MicFormat {
            rate: RATE,
            channels: 1,
        })
        .unwrap();
        let input: Vec<i16> = (0..1000).map(|i| (i * 37 % 65536 - 32768) as i16).collect();
        let mut out = c.convert(&Pcm::I16(input[..333].to_vec()));
        out.extend(c.convert(&Pcm::I16(input[333..].to_vec())));
        assert_eq!(out, input);
    }

    #[test]
    fn stereo_48k_float_becomes_mono_24k_whatever_the_buffer_size() {
        let fmt = MicFormat {
            rate: 48_000,
            channels: 2,
        };
        // 100 ms of a 440 Hz tone, left and right equal, as f32.
        let frames = 4800;
        let mut interleaved = Vec::new();
        for i in 0..frames {
            let v = (i as f32 * 440.0 * std::f32::consts::TAU / 48_000.0).sin() * 0.5;
            interleaved.extend([v, v]);
        }
        let mut whole = PcmConverter::new(fmt).unwrap();
        let one = whole.convert(&Pcm::F32(interleaved.clone()));
        assert_eq!(one.len(), frames / 2);
        // Odd buffer sizes split frames between buffers.
        let mut split = PcmConverter::new(fmt).unwrap();
        let mut many = Vec::new();
        for part in interleaved.chunks(331) {
            many.extend(split.convert(&Pcm::F32(part.to_vec())));
        }
        assert_eq!(many, one);
        let peak = one.iter().map(|s| s.unsigned_abs()).max().unwrap();
        assert!((16_000..=16_500).contains(&peak), "peak {peak}");
    }

    #[test]
    fn upsampling_interpolates_and_clips_out_of_range_floats() {
        let mut c = PcmConverter::new(MicFormat {
            rate: 12_000,
            channels: 1,
        })
        .unwrap();
        assert_eq!(c.convert(&Pcm::I16(vec![0, 100, 200])), vec![0, 50, 100, 150, 200]);
        assert_eq!(c.convert(&Pcm::I16(vec![300])), vec![250, 300]);
        let mut f = PcmConverter::new(MicFormat {
            rate: RATE,
            channels: 1,
        })
        .unwrap();
        assert_eq!(
            f.convert(&Pcm::F32(vec![2.0, -2.0, f32::NAN])),
            vec![i16::MAX, i16::MIN, 0]
        );
        assert!(PcmConverter::new(MicFormat { rate: 0, channels: 1 }).is_err());
    }

    #[test]
    fn chunks_are_40_ms_little_endian_and_the_tail_is_flushed() {
        assert_eq!(CHUNK_SAMPLES, 960);
        let mut ch = PcmChunker::default();
        assert!(ch.push(&[1; 900]).is_empty());
        let chunks = ch.push(&[-2; 1100]);
        assert_eq!(chunks.len(), 2);
        assert!(chunks.iter().all(|c| c.len() == CHUNK_SAMPLES * 2));
        assert_eq!(&chunks[0][..2], &[1, 0]);
        assert_eq!(&chunks[1][CHUNK_SAMPLES * 2 - 2..], &[0xfe, 0xff]);
        assert_eq!(ch.flush().unwrap().len(), 80 * 2);
        assert_eq!(ch.flush(), None);
    }

    struct Scripted {
        reads: Vec<Option<Pcm>>,
        stops: std::rc::Rc<std::cell::Cell<u32>>,
    }

    impl Mic for Scripted {
        fn start(&mut self) -> Result<MicFormat, String> {
            Ok(MicFormat {
                rate: RATE,
                channels: 1,
            })
        }
        fn read(&mut self, _t: Duration) -> Result<Option<Pcm>, String> {
            Ok(if self.reads.is_empty() {
                None
            } else {
                self.reads.remove(0)
            })
        }
        fn stop(&mut self) {
            self.stops.set(self.stops.get() + 1);
        }
    }

    #[test]
    fn the_recorder_stops_at_the_brains_limit_and_closes_the_mic_once() {
        let stops = std::rc::Rc::new(std::cell::Cell::new(0));
        let second = vec![7; RATE as usize];
        let reads = (0..MAX_SECONDS + 1).map(|_| Some(Pcm::I16(second.clone()))).collect();
        let mut r = Recorder::start(Box::new(Scripted {
            reads,
            stops: stops.clone(),
        }))
        .unwrap();
        let mut sent = 0;
        loop {
            let read = r.read(Duration::ZERO).unwrap();
            sent += read.chunks.iter().map(Vec::len).sum::<usize>();
            if read.ended {
                assert!(read.full);
                break;
            }
        }
        sent += r.finish().map_or(0, |t| t.len());
        assert_eq!(sent, MAX_SAMPLES * 2, "exactly the brain's limit");
        drop(r);
        assert_eq!(stops.get(), 1);

        // A source that ends is not a full recording; dropping stops the mic.
        let mut r = Recorder::start(Box::new(Scripted {
            reads: vec![Some(Pcm::I16(vec![1; 10]))],
            stops: stops.clone(),
        }))
        .unwrap();
        assert!(!r.read(Duration::ZERO).unwrap().ended);
        assert_eq!(
            r.read(Duration::ZERO).unwrap(),
            Read {
                ended: true,
                ..Read::default()
            }
        );
        assert_eq!(r.samples(), 10);
        drop(r);
        assert_eq!(stops.get(), 2);
    }
}
