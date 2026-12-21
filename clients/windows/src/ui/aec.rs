//! Full-duplex Acoustic Echo Cancellation (NLMS), voice barge-in detection,
//! loopback microphone detection, and PCM resampling (100% OS-neutral).
//!
//! Reference playback audio (from Windows WASAPI loopback and/or `VoicePlayer`)
//! stays strictly in RAM inside a bounded ring buffer and is never written to
//! disk or sent over the network.

use std::collections::VecDeque;

pub const SAMPLE_RATE: u32 = 24_000;
/// Adaptive FIR filter length: 480 taps = 20 ms acoustic impulse window at 24 kHz.
pub const FILTER_TAPS: usize = 480;
/// Maximum buffered playback reference samples (1.0 second at 24 kHz).
const MAX_REF_SAMPLES: usize = SAMPLE_RATE as usize;
/// Normalized LMS adaptation step size.
const NLMS_MU: f32 = 0.25;
/// Regularization floor preventing division by near-zero reference energy.
const NLMS_EPS: f32 = 1e-4;
/// Slight tap leakage prevents weight drift on silent/DC segments.
const NLMS_LEAK: f32 = 0.9997;
/// Reference RMS threshold above which speaker audio is considered active.
const REF_ACTIVE_RMS: f32 = 0.008;
/// Residual RMS threshold above which human speech breakthrough counts as barge-in.
const BARGE_IN_RMS: f32 = 0.045;
/// Consecutive chunks (~80 ms at 40 ms/chunk) required to trigger voice barge-in.
const BARGE_IN_CHUNKS: u8 = 2;

/// True when a Windows capture device name is a virtual loopback / "Stereo Mix"
/// device that records speaker output directly rather than a physical microphone.
pub fn is_loopback_mic_name(name: &str) -> bool {
    let low = name.trim().to_lowercase();
    if low.is_empty() {
        return false;
    }
    const MARKERS: &[&str] = &[
        "stereo mix",
        "立体声混音",
        "what u hear",
        "wave out mix",
        "loopback",
        "vb-audio",
        "cable output",
    ];
    MARKERS.iter().any(|m| low.contains(m))
}

/// Resample interleaved `f32` audio (`-1.0..=1.0`) from `src_rate` / `channels`
/// into 24 kHz mono `f32` samples using linear interpolation.
pub fn resample_to_24k_mono(interleaved: &[f32], src_rate: u32, channels: u16) -> Vec<f32> {
    let ch = usize::from(channels);
    if ch == 0 || src_rate == 0 || interleaved.len() < ch {
        return Vec::new();
    }
    let frames = interleaved.len() / ch;
    let mut mono = Vec::with_capacity(frames);
    let inv_ch = 1.0 / ch as f32;
    for frame in interleaved.chunks_exact(ch) {
        let mut sum = 0.0f32;
        for &s in frame {
            if s.is_finite() {
                sum += s.clamp(-1.0, 1.0);
            }
        }
        mono.push(sum * inv_ch);
    }
    if src_rate == SAMPLE_RATE || mono.len() <= 1 {
        return mono;
    }
    const MAX_RESAMPLED_SAMPLES: usize = SAMPLE_RATE as usize * 10;
    let ratio = src_rate as f64 / SAMPLE_RATE as f64;
    let out_len = ((mono.len() as f64) / ratio)
        .floor()
        .clamp(1.0, MAX_RESAMPLED_SAMPLES as f64) as usize;
    let mut out = Vec::with_capacity(out_len);
    for i in 0..out_len {
        let pos = i as f64 * ratio;
        let idx = pos.floor() as usize;
        let frac = (pos - idx as f64) as f32;
        let a = mono.get(idx).copied().unwrap_or(0.0);
        let b = mono.get(idx + 1).copied().unwrap_or(a);
        out.push(a + (b - a) * frac);
    }
    out
}

/// Convert 16-bit signed LE PCM bytes into normalized `-1.0..=1.0` `f32` samples.
pub fn pcm16_to_f32(pcm: &[u8]) -> Vec<f32> {
    let mut out = Vec::with_capacity(pcm.len() / 2);
    for pair in pcm.chunks_exact(2) {
        out.push(i16::from_le_bytes([pair[0], pair[1]]) as f32 / 32768.0);
    }
    out
}

/// Convert normalized `f32` samples into 16-bit signed LE PCM bytes with clamping.
pub fn f32_to_pcm16(samples: &[f32]) -> Vec<u8> {
    let mut out = Vec::with_capacity(samples.len() * 2);
    for &s in samples {
        let clean = if s.is_finite() { s.clamp(-1.0, 1.0) } else { 0.0 };
        let v = (clean * 32767.0).round() as i16;
        out.extend_from_slice(&v.to_le_bytes());
    }
    out
}

fn slice_rms(samples: &[f32]) -> f32 {
    if samples.is_empty() {
        return 0.0;
    }
    let mut sum_sq = 0.0f64;
    for &s in samples {
        if s.is_finite() {
            let v = f64::from(s);
            sum_sq += v * v;
        }
    }
    (sum_sq / samples.len() as f64).sqrt() as f32
}

/// Adaptive Normalized LMS acoustic echo canceller with double-talk freeze
/// and sustained voice barge-in detection.
pub struct AecFilter {
    weights: Vec<f32>,
    /// Mirrored circular delay line (`2 * taps` entries) so `&delay_line[head..head + taps]`
    /// is always a contiguous newest-to-oldest slice with zero per-sample memmove.
    delay_line: Vec<f32>,
    head: usize,
    ref_queue: VecDeque<f32>,
    barge_streak: u8,
}

impl Default for AecFilter {
    fn default() -> Self {
        Self::new(FILTER_TAPS)
    }
}

impl AecFilter {
    pub fn new(taps: usize) -> Self {
        let n = taps.clamp(16, 1024);
        Self {
            weights: vec![0.0; n],
            delay_line: vec![0.0; n * 2],
            head: 0,
            ref_queue: VecDeque::with_capacity(SAMPLE_RATE as usize / 4),
            barge_streak: 0,
        }
    }

    /// Clear filter weights, delay line, and queued playback reference.
    pub fn reset(&mut self) {
        self.weights.fill(0.0);
        self.delay_line.fill(0.0);
        self.head = 0;
        self.ref_queue.clear();
        self.barge_streak = 0;
    }

    /// Append 24 kHz mono `f32` playback reference samples into the bounded RAM queue.
    pub fn push_reference_f32(&mut self, samples: &[f32]) {
        for &s in samples {
            let v = if s.is_finite() { s.clamp(-1.0, 1.0) } else { 0.0 };
            if self.ref_queue.len() >= MAX_REF_SAMPLES {
                self.ref_queue.pop_front();
            }
            self.ref_queue.push_back(v);
        }
    }

    /// Append 24 kHz mono PCM16LE playback reference bytes into the bounded RAM queue.
    pub fn push_reference_pcm(&mut self, pcm16: &[u8]) {
        for pair in pcm16.chunks_exact(2) {
            let v = i16::from_le_bytes([pair[0], pair[1]]) as f32 / 32768.0;
            if self.ref_queue.len() >= MAX_REF_SAMPLES {
                self.ref_queue.pop_front();
            }
            self.ref_queue.push_back(v);
        }
    }

    /// Number of queued reference samples awaiting alignment.
    pub fn buffered_ref_samples(&self) -> usize {
        self.ref_queue.len()
    }

    /// Process one 24 kHz mono PCM16LE microphone chunk.
    ///
    /// Returns `(cleaned_pcm16, barge_in)` where `barge_in` is `true` when
    /// sustained near-end human speech breaks through active speaker playback.
    pub fn process_chunk(&mut self, mic_pcm16: &[u8]) -> (Vec<u8>, bool) {
        let even = mic_pcm16.len() - (mic_pcm16.len() % 2);
        if even == 0 {
            return (Vec::new(), false);
        }
        let mic = pcm16_to_f32(&mic_pcm16[..even]);
        let n = mic.len();

        // Pull aligned reference samples; keep latency bounded if loopback ran ahead.
        let max_backlog = n.saturating_mul(4).max(FILTER_TAPS * 2);
        if self.ref_queue.len() > max_backlog {
            let drop_n = self.ref_queue.len() - max_backlog;
            self.ref_queue.drain(..drop_n);
        }
        let mut ref_chunk = vec![0.0f32; n];
        for dst in &mut ref_chunk {
            *dst = self.ref_queue.pop_front().unwrap_or(0.0);
        }

        let ref_rms = slice_rms(&ref_chunk);
        if ref_rms < REF_ACTIVE_RMS {
            // No active playback reference: keep delay line updated with zeros and
            // pass microphone speech through transparently without coloration.
            self.barge_streak = 0;
            self.delay_line.fill(0.0);
            self.head = 0;
            return (mic_pcm16[..even].to_vec(), false);
        }

        let mic_rms = slice_rms(&mic);
        let double_talk = mic_rms > ref_rms * 2.2;
        let taps = self.weights.len();
        let mut err_buf = Vec::with_capacity(n);
        let mut unstable = false;

        for i in 0..n {
            // Advance circular head backward by 1 and mirror into both halves so
            // `x_slice` is a contiguous `[x(t), x(t-1), ..., x(t-taps+1)]` view.
            self.head = if self.head == 0 { taps - 1 } else { self.head - 1 };
            let r = ref_chunk[i];
            self.delay_line[self.head] = r;
            self.delay_line[self.head + taps] = r;
            let x_slice = &self.delay_line[self.head..self.head + taps];

            let mut pred = 0.0f32;
            let mut norm = NLMS_EPS;
            for (&w, &x) in self.weights.iter().zip(x_slice.iter()) {
                pred += w * x;
                norm += x * x;
            }
            let err = mic[i] - pred;
            if !err.is_finite() || !norm.is_finite() {
                unstable = true;
                break;
            }
            if !double_talk {
                let step = (NLMS_MU * err) / norm;
                for (w, &x) in self.weights.iter_mut().zip(x_slice.iter()) {
                    let next = *w * NLMS_LEAK + step * x;
                    *w = if next.is_finite() { next.clamp(-4.0, 4.0) } else { 0.0 };
                }
            }
            err_buf.push(err.clamp(-1.0, 1.0));
        }

        if unstable {
            self.reset();
            return (mic_pcm16[..even].to_vec(), false);
        }

        let err_rms = slice_rms(&err_buf);
        let breakthrough = err_rms > BARGE_IN_RMS && err_rms > ref_rms * 0.65;
        if breakthrough {
            self.barge_streak = self.barge_streak.saturating_add(1);
        } else {
            self.barge_streak = 0;
        }
        let barge_in = self.barge_streak >= BARGE_IN_CHUNKS;
        if barge_in {
            // Reset streak after emitting barge-in so sustained speech does not
            // spam UI wakeup messages on every 40 ms chunk.
            self.barge_streak = 0;
        }

        // Gentle residual echo attenuation when speakers are active and no near-end
        // voice breakthrough is detected, preventing TTS bleed from triggering ASR.
        if !barge_in && !double_talk && err_rms < ref_rms * 0.50 {
            let gain = if err_rms < ref_rms * 0.25 { 0.15 } else { 0.35 };
            for s in &mut err_buf {
                *s *= gain;
            }
        }

        (f32_to_pcm16(&err_buf), barge_in)
    }
}

/// Decision returned by [`ClickToTalkVad::feed_pcm16`] after each microphone chunk.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum VadDecision {
    /// Keep recording.
    Continue,
    /// Speech was heard and followed by sustained silence: end the utterance now.
    EndOfSpeech,
    /// No speech was detected for the entire initial listening window.
    NoSpeechTimeout,
}

/// Adaptive endpoint detector for click-to-talk (toggle Mic button) recordings.
///
/// Hold-to-talk shortcuts stop on key release; clicking the Mic button previously
/// recorded indefinitely until clicked a second time. This state machine calibrates
/// to the room noise floor, ignores initial button-click transients, waits for
/// sustained voice onset, and automatically ends the utterance once the speaker
/// has been quiet for [`Self::SILENCE_HANGOVER_MS`].
pub struct ClickToTalkVad {
    noise_dbfs: f32,
    elapsed_ms: u64,
    speech_ms: u64,
    silence_ms: u64,
    heard_speech: bool,
    finished: bool,
}

impl Default for ClickToTalkVad {
    fn default() -> Self {
        Self::new()
    }
}

impl ClickToTalkVad {
    /// Ignore the first 160 ms after clicking the Mic icon so mouse-up transients
    /// never arm speech onset while the noise floor calibrates.
    pub const ARM_SETTLE_MS: u64 = 160;
    /// Cumulative voice duration required before silence can auto-end the utterance.
    pub const MIN_SPEECH_MS: u64 = 160;
    /// Continuous quiet time after speech before ending the utterance.
    pub const SILENCE_HANGOVER_MS: u64 = 1_100;
    /// Stop automatically if the user clicked Mic and never spoke.
    pub const NO_SPEECH_TIMEOUT_MS: u64 = 10_000;
    /// Absolute voice onset floor (dBFS) and margin above adaptive room noise.
    const VOICE_MIN_DBFS: f32 = -44.0;
    const VOICE_MARGIN_DB: f32 = 10.0;
    /// Hysteresis ceiling (dBFS) for quiet frames after voice onset.
    const QUIET_MIN_DBFS: f32 = -47.0;
    const QUIET_MARGIN_DB: f32 = 6.0;

    pub fn new() -> Self {
        Self {
            noise_dbfs: -58.0,
            elapsed_ms: 0,
            speech_ms: 0,
            silence_ms: 0,
            heard_speech: false,
            finished: false,
        }
    }

    /// Feed one mono 16-bit LE PCM chunk at `sample_rate` Hz.
    pub fn feed_pcm16(&mut self, pcm16: &[u8], sample_rate: u32) -> VadDecision {
        if self.finished || sample_rate == 0 {
            return VadDecision::Continue;
        }
        let samples = pcm16.len() / 2;
        if samples == 0 {
            return VadDecision::Continue;
        }
        let chunk_ms = ((samples as u64).saturating_mul(1_000) / u64::from(sample_rate)).max(1);
        let db = pcm16_rms_dbfs(&pcm16[..samples * 2]);
        let first_chunk = self.elapsed_ms == 0;
        self.elapsed_ms = self.elapsed_ms.saturating_add(chunk_ms);

        // During the initial settle window (right after clicking the Mic icon), take
        // the minimum ambient level so steady fan noise calibrates the floor while
        // a single mouse-click transient on chunk 1 does not raise it.
        if self.elapsed_ms <= Self::ARM_SETTLE_MS {
            let clamped = db.clamp(-72.0, -30.0);
            self.noise_dbfs = if first_chunk {
                clamped
            } else {
                self.noise_dbfs.min(clamped)
            };
            return VadDecision::Continue;
        }

        let voice_thresh = Self::VOICE_MIN_DBFS.max(self.noise_dbfs + Self::VOICE_MARGIN_DB);
        let quiet_thresh = Self::QUIET_MIN_DBFS.max(self.noise_dbfs + Self::QUIET_MARGIN_DB);
        let is_voice = db > voice_thresh;
        let is_quiet = db <= quiet_thresh;

        // Track room noise on quiet frames, and before speech onset on moderate ambient noise.
        if is_quiet || (!self.heard_speech && !is_voice) {
            let clamped = db.clamp(-72.0, -30.0);
            self.noise_dbfs = (0.92 * self.noise_dbfs + 0.08 * clamped).clamp(-72.0, -30.0);
        }

        if is_voice {
            self.speech_ms = self.speech_ms.saturating_add(chunk_ms);
            self.silence_ms = 0;
            if self.speech_ms >= Self::MIN_SPEECH_MS {
                self.heard_speech = true;
            }
            return VadDecision::Continue;
        }

        if !self.heard_speech {
            // Transient click/bump shorter than MIN_SPEECH_MS resets on quiet so
            // scattered noise bursts cannot accumulate into a false onset.
            if is_quiet {
                self.speech_ms = 0;
            }
            if self.elapsed_ms >= Self::NO_SPEECH_TIMEOUT_MS {
                self.finished = true;
                return VadDecision::NoSpeechTimeout;
            }
            return VadDecision::Continue;
        }

        if is_quiet {
            self.silence_ms = self.silence_ms.saturating_add(chunk_ms);
            if self.silence_ms >= Self::SILENCE_HANGOVER_MS {
                self.finished = true;
                return VadDecision::EndOfSpeech;
            }
        } else {
            // Soft trailing syllable between quiet and full voice keeps the utterance open.
            self.silence_ms = 0;
        }
        VadDecision::Continue
    }
}

fn pcm16_rms_dbfs(pcm16: &[u8]) -> f32 {
    let samples = pcm16.len() / 2;
    if samples == 0 {
        return -96.0;
    }
    let mut sum_sq = 0.0f64;
    for pair in pcm16.chunks_exact(2) {
        let s = f64::from(i16::from_le_bytes([pair[0], pair[1]])) / 32768.0;
        sum_sq += s * s;
    }
    let rms = (sum_sq / samples as f64).sqrt();
    if rms <= 1e-6 {
        return -96.0;
    }
    (20.0 * rms.log10()) as f32
}

#[cfg(test)]
mod tests {
    use super::*;

    fn synthetic_reference(len: usize) -> Vec<f32> {
        // Pseudo-broadband multi-tone + LCG speech-like excitation for fast NLMS convergence.
        let mut state: u32 = 0x1234_5678;
        (0..len)
            .map(|i| {
                state = state.wrapping_mul(1_664_525).wrapping_add(1_013_904_223);
                let noise = ((state >> 16) as f32 / 32768.0 - 1.0) * 0.25;
                let tone = (i as f32 * 0.09).sin() * 0.12 + (i as f32 * 0.21).cos() * 0.08;
                (noise + tone).clamp(-0.9, 0.9)
            })
            .collect()
    }

    #[test]
    fn cancels_delayed_speaker_echo_by_over_10_db() {
        let mut aec = AecFilter::new(128);
        let chunk_samples = 960;
        let delay = 24usize;
        let total = chunk_samples * 10;
        let reference = synthetic_reference(total);
        // Simulate acoustic path: 24-sample delay, 0.6x gain + 40-sample reflection 0.2x.
        let mut mic = vec![0.0f32; total];
        for i in 0..total {
            let mut y = 0.0f32;
            if i >= delay {
                y += 0.6 * reference[i - delay];
            }
            if i >= delay + 16 {
                y += 0.2 * reference[i - delay - 16];
            }
            mic[i] = y.clamp(-1.0, 1.0);
        }

        let mut last_in_rms = 0.0f32;
        let mut last_out_rms = 0.0f32;
        for c in 0..10 {
            let r_slice = &reference[c * chunk_samples..(c + 1) * chunk_samples];
            let m_slice = &mic[c * chunk_samples..(c + 1) * chunk_samples];
            aec.push_reference_f32(r_slice);
            let mic_bytes = f32_to_pcm16(m_slice);
            let (out_bytes, barge) = aec.process_chunk(&mic_bytes);
            assert!(!barge, "pure speaker echo must not trigger barge-in");
            if c == 9 {
                last_in_rms = slice_rms(m_slice);
                last_out_rms = slice_rms(&pcm16_to_f32(&out_bytes));
            }
        }
        let reduction_db = 20.0 * (last_in_rms / last_out_rms.max(1e-6)).log10();
        assert!(
            reduction_db >= 12.0,
            "expected >= 12 dB echo reduction, got {reduction_db:.1} dB (in={last_in_rms:.4}, out={last_out_rms:.4})"
        );
    }

    #[test]
    fn transparent_when_speakers_are_silent() {
        let mut aec = AecFilter::default();
        let speech: Vec<f32> = (0..960).map(|i| (i as f32 * 0.12).sin() * 0.35).collect();
        let bytes = f32_to_pcm16(&speech);
        let (out, barge) = aec.process_chunk(&bytes);
        assert_eq!(out, bytes);
        assert!(!barge);
    }

    #[test]
    fn detects_sustained_near_end_barge_in_over_playback() {
        let mut aec = AecFilter::new(128);
        let chunk_samples = 960;
        let reference = synthetic_reference(chunk_samples * 5);
        let mut triggered = false;
        for c in 0..5 {
            let r_slice = &reference[c * chunk_samples..(c + 1) * chunk_samples];
            aec.push_reference_f32(r_slice);
            let mic: Vec<f32> = r_slice
                .iter()
                .enumerate()
                .map(|(i, &r)| {
                    // Add strong near-end voice on chunks 2..4.
                    let voice = if c >= 2 { (i as f32 * 0.14).sin() * 0.55 } else { 0.0 };
                    (r * 0.3 + voice).clamp(-1.0, 1.0)
                })
                .collect();
            let (_, barge) = aec.process_chunk(&f32_to_pcm16(&mic));
            if c < 2 {
                assert!(!barge);
            }
            if barge {
                triggered = true;
            }
        }
        assert!(triggered, "expected sustained near-end speech to trigger barge-in");
    }

    #[test]
    fn handles_odd_bytes_empty_and_non_finite_inputs_safely() {
        let mut aec = AecFilter::default();
        aec.push_reference_f32(&[f32::NAN, f32::INFINITY, f32::NEG_INFINITY, 0.2]);
        let (empty, barge) = aec.process_chunk(&[]);
        assert!(empty.is_empty() && !barge);
        let (one, barge) = aec.process_chunk(&[0x42]);
        assert!(one.is_empty() && !barge);
        let (trimmed, _) = aec.process_chunk(&[0x00, 0x10, 0xFF]);
        assert_eq!(trimmed.len(), 2);
    }

    #[test]
    fn resamples_48k_stereo_to_24k_mono_and_detects_loopback_devices() {
        let mut stereo_48k = Vec::with_capacity(960 * 2);
        for i in 0..960 {
            let v = (i as f32 * 0.05).sin() * 0.5;
            stereo_48k.push(v);
            stereo_48k.push(v);
        }
        let mono_24k = resample_to_24k_mono(&stereo_48k, 48_000, 2);
        assert_eq!(mono_24k.len(), 480);
        assert!((mono_24k[10] - (20.0f32 * 0.05).sin() * 0.5).abs() < 0.02);

        assert!(is_loopback_mic_name("Stereo Mix (Realtek(R) Audio)"));
        assert!(is_loopback_mic_name("立体声混音 (Realtek High Definition Audio)"));
        assert!(is_loopback_mic_name("CABLE Output (VB-Audio Virtual Cable)"));
        assert!(!is_loopback_mic_name("Microphone Array (Intel Smart Sound)"));

        // Malformed ultra-low driver sample rate is capped rather than exhausting memory.
        let capped = resample_to_24k_mono(&[0.1f32; 100], 1, 1);
        assert!(capped.len() <= SAMPLE_RATE as usize * 10);
    }

    #[test]
    fn barge_in_resets_streak_after_firing() {
        let mut aec = AecFilter::new(64);
        let chunk_samples = 960;
        let reference = synthetic_reference(chunk_samples * 4);
        let mut triggers = Vec::new();
        for c in 0..4 {
            let r_slice = &reference[c * chunk_samples..(c + 1) * chunk_samples];
            aec.push_reference_f32(r_slice);
            let mic: Vec<f32> = r_slice
                .iter()
                .enumerate()
                .map(|(i, &r)| (r * 0.25 + (i as f32 * 0.14).sin() * 0.6).clamp(-1.0, 1.0))
                .collect();
            let (_, barge) = aec.process_chunk(&f32_to_pcm16(&mic));
            triggers.push(barge);
        }
        // Fires on chunks 1 and 3 (every BARGE_IN_CHUNKS=2 chunks), not on consecutive chunks 1,2,3.
        assert_eq!(triggers, vec![false, true, false, true]);
    }

    fn tone_chunk_pcm16(amp: f32, ms: u32) -> Vec<u8> {
        let n = (SAMPLE_RATE as usize * ms as usize) / 1_000;
        let samples: Vec<f32> = (0..n).map(|i| (i as f32 * 0.14).sin() * amp).collect();
        f32_to_pcm16(&samples)
    }

    #[test]
    fn click_to_talk_vad_stops_after_speech_and_silence_hangover() {
        let mut vad = ClickToTalkVad::new();
        let quiet = tone_chunk_pcm16(0.0005, 40);
        let speech = tone_chunk_pcm16(0.18, 40);

        // Initial settle + mouse click impulse must NOT trigger speech onset.
        assert_eq!(vad.feed_pcm16(&speech, SAMPLE_RATE), VadDecision::Continue);
        for _ in 0..4 {
            assert_eq!(vad.feed_pcm16(&quiet, SAMPLE_RATE), VadDecision::Continue);
        }

        // Real speech (400 ms), short mid-sentence breath pause (480 ms), then more speech (240 ms).
        for _ in 0..10 {
            assert_eq!(vad.feed_pcm16(&speech, SAMPLE_RATE), VadDecision::Continue);
        }
        for _ in 0..12 {
            assert_eq!(vad.feed_pcm16(&quiet, SAMPLE_RATE), VadDecision::Continue);
        }
        for _ in 0..6 {
            assert_eq!(vad.feed_pcm16(&speech, SAMPLE_RATE), VadDecision::Continue);
        }

        // Trailing silence reaches SILENCE_HANGOVER_MS (~1100 ms = 28 chunks of 40 ms).
        let mut ended_at = None;
        for idx in 1..=35 {
            if vad.feed_pcm16(&quiet, SAMPLE_RATE) == VadDecision::EndOfSpeech {
                ended_at = Some(idx * 40);
                break;
            }
        }
        assert_eq!(ended_at, Some(1_120));
        // Latches finished so duplicate stop signals are never emitted.
        assert_eq!(vad.feed_pcm16(&quiet, SAMPLE_RATE), VadDecision::Continue);
    }

    #[test]
    fn click_to_talk_vad_ignores_brief_clicks_and_times_out_on_silence() {
        let mut vad = ClickToTalkVad::new();
        let quiet = tone_chunk_pcm16(0.0005, 40);
        let click = tone_chunk_pcm16(0.25, 40);

        // Settle period.
        for _ in 0..5 {
            assert_eq!(vad.feed_pcm16(&quiet, SAMPLE_RATE), VadDecision::Continue);
        }
        // One isolated 40 ms click (< MIN_SPEECH_MS) followed by quiet must NOT count as speech.
        assert_eq!(vad.feed_pcm16(&click, SAMPLE_RATE), VadDecision::Continue);
        for _ in 0..40 {
            assert_eq!(vad.feed_pcm16(&quiet, SAMPLE_RATE), VadDecision::Continue);
        }

        // Prolonged silence eventually hits NO_SPEECH_TIMEOUT_MS.
        let mut timed_out = false;
        for _ in 0..240 {
            if vad.feed_pcm16(&quiet, SAMPLE_RATE) == VadDecision::NoSpeechTimeout {
                timed_out = true;
                break;
            }
        }
        assert!(timed_out, "expected no-speech timeout on prolonged silence");
    }

    #[test]
    fn click_to_talk_vad_adapts_to_steady_fan_noise() {
        let mut vad = ClickToTalkVad::new();
        // Steady laptop fan hum (~ -36 dBFS, amp ~ 0.022).
        let fan = tone_chunk_pcm16(0.022, 40);
        let voice = tone_chunk_pcm16(0.25, 40);

        // 2 seconds of pure fan noise must NOT falsely trigger speech onset.
        for _ in 0..50 {
            assert_eq!(vad.feed_pcm16(&fan, SAMPLE_RATE), VadDecision::Continue);
        }
        // Clear speech over fan noise followed by return to fan noise triggers EndOfSpeech.
        for _ in 0..8 {
            assert_eq!(vad.feed_pcm16(&voice, SAMPLE_RATE), VadDecision::Continue);
        }
        let mut ended = false;
        for _ in 0..35 {
            if vad.feed_pcm16(&fan, SAMPLE_RATE) == VadDecision::EndOfSpeech {
                ended = true;
                break;
            }
        }
        assert!(ended, "expected EndOfSpeech when returning to steady fan noise");
    }
}
