//! Audio for push to talk: any microphone format to the 24 kHz mono 16-bit
//! little-endian PCM the brain takes, in 20 to 40 ms chunks. Mirrors
//! `PCMConverter`, `PCMChunker` and `AudioLevel` in `app/Sources/FreefallClient/Audio.swift`.

/// `audio_in` sample rate (protocol: PCM16 24 kHz mono).
pub const RATE: u32 = 24_000;

/// Streaming linear resampler to 24 kHz mono. Channels are averaged.
pub struct Resampler {
    channels: usize,
    step: f64,
    phase: f64,
    prev: f32,
}

impl Resampler {
    pub fn new(src_rate: u32, channels: u16) -> Self {
        Resampler {
            channels: channels.max(1) as usize,
            step: src_rate.max(1) as f64 / RATE as f64,
            phase: 0.0,
            prev: 0.0,
        }
    }

    /// Interleaved samples in -1.0..=1.0; returns 24 kHz mono PCM16.
    pub fn push_f32(&mut self, input: &[f32]) -> Vec<i16> {
        let mut out = Vec::with_capacity((input.len() as f64 / self.channels as f64 / self.step) as usize + 2);
        for frame in input.chunks_exact(self.channels) {
            let x = frame.iter().sum::<f32>() / self.channels as f32;
            while self.phase < 1.0 {
                let v = self.prev + (x - self.prev) * self.phase as f32;
                out.push((v.clamp(-1.0, 1.0) * 32767.0) as i16);
                self.phase += self.step;
            }
            self.phase -= 1.0;
            self.prev = x;
        }
        out
    }

    pub fn push_i16(&mut self, input: &[i16]) -> Vec<i16> {
        let f: Vec<f32> = input.iter().map(|s| *s as f32 / 32768.0).collect();
        self.push_f32(&f)
    }
}

/// Fixed-size chunks (default 40 ms = 960 samples), as `PCMChunker`.
pub struct Chunker {
    per_chunk: usize,
    pending: Vec<i16>,
}

impl Chunker {
    pub fn new(chunk_ms: u32) -> Self {
        assert!((20..=40).contains(&chunk_ms), "chunks are 20-40 ms");
        Chunker {
            per_chunk: (RATE * chunk_ms / 1000) as usize,
            pending: Vec::new(),
        }
    }

    pub fn per_chunk(&self) -> usize {
        self.per_chunk
    }

    /// Whole chunks as little-endian bytes.
    pub fn push(&mut self, samples: &[i16]) -> Vec<Vec<u8>> {
        self.pending.extend_from_slice(samples);
        let mut out = Vec::new();
        while self.pending.len() >= self.per_chunk {
            let rest = self.pending.split_off(self.per_chunk);
            out.push(le_bytes(&std::mem::replace(&mut self.pending, rest)));
        }
        out
    }

    /// What is left (shorter than a chunk), when the key is released.
    pub fn flush(&mut self) -> Option<Vec<u8>> {
        if self.pending.is_empty() {
            None
        } else {
            Some(le_bytes(&std::mem::take(&mut self.pending)))
        }
    }
}

pub fn le_bytes(samples: &[i16]) -> Vec<u8> {
    samples.iter().flat_map(|s| s.to_le_bytes()).collect()
}

/// RMS level 0..=1 (dBFS -50..0 mapped linearly), for the listening rings.
pub fn level(samples: &[i16]) -> f64 {
    if samples.is_empty() {
        return 0.0;
    }
    let mean = samples.iter().map(|s| (*s as f64 / 32768.0).powi(2)).sum::<f64>() / samples.len() as f64;
    let rms = mean.sqrt();
    if rms <= 0.0 {
        return 0.0;
    }
    ((20.0 * rms.log10() + 50.0) / 50.0).clamp(0.0, 1.0)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sine(rate: u32, hz: f32, secs: f32) -> Vec<f32> {
        (0..(rate as f32 * secs) as usize)
            .map(|i| (2.0 * std::f32::consts::PI * hz * i as f32 / rate as f32).sin() * 0.5)
            .collect()
    }

    #[test]
    fn resampling_keeps_the_duration_at_24k() {
        for rate in [48_000u32, 44_100, 16_000, 24_000] {
            let mut r = Resampler::new(rate, 1);
            let out = r.push_f32(&sine(rate, 440.0, 1.0));
            assert!((out.len() as i64 - 24_000).abs() <= 2, "{rate}: {}", out.len());
        }
    }

    #[test]
    fn stereo_is_averaged_and_a_silent_channel_halves_the_level() {
        let mut r = Resampler::new(24_000, 2);
        let interleaved: Vec<f32> = (0..2400).flat_map(|_| [0.8f32, 0.0]).collect();
        let out = r.push_f32(&interleaved);
        let peak = out.iter().map(|s| s.abs()).max().unwrap();
        assert!((peak as f32 / 32767.0 - 0.4).abs() < 0.01, "{peak}");
    }

    #[test]
    fn a_stream_in_pieces_equals_one_push() {
        let all = sine(48_000, 300.0, 0.2);
        let whole = Resampler::new(48_000, 1).push_f32(&all);
        let mut r = Resampler::new(48_000, 1);
        let parts: Vec<i16> = all.chunks(333).flat_map(|c| r.push_f32(c)).collect();
        assert_eq!(whole, parts);
    }

    #[test]
    fn chunks_are_40_ms_little_endian_and_the_tail_flushes() {
        let mut c = Chunker::new(40);
        assert_eq!(c.per_chunk(), 960);
        let samples: Vec<i16> = (0..2000).map(|i| i as i16).collect();
        let chunks = c.push(&samples);
        assert_eq!(chunks.len(), 2);
        assert_eq!(chunks[0].len(), 1920);
        assert_eq!(&chunks[0][..4], &[0, 0, 1, 0]);
        let tail = c.flush().unwrap();
        assert_eq!(tail.len(), (2000 - 1920) * 2);
        assert!(c.flush().is_none());
    }

    #[test]
    #[should_panic(expected = "20-40 ms")]
    fn chunk_sizes_outside_the_protocol_are_refused() {
        Chunker::new(100);
    }

    #[test]
    fn level_is_zero_for_silence_and_one_for_full_scale() {
        assert_eq!(level(&[]), 0.0);
        assert_eq!(level(&[0; 100]), 0.0);
        assert!(level(&[i16::MAX; 100]) > 0.99);
        assert!(level(&[1000; 100]) > 0.0 && level(&[1000; 100]) < 0.7);
    }
}
