//! Microphone capture and agent voice playback (cpal; WASAPI on Windows).
//!
//! The brain speaks PCM16 24 kHz mono both ways: microphone audio goes out as
//! `AudioIn` media frames in 20 ms chunks (480 samples), and `voice_out`
//! chunks from the brain are played as they arrive.

use std::collections::VecDeque;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};

use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
use cpal::{FromSample, Sample, SampleFormat, SizedSample, StreamConfig};

/// The sample rate the brain uses for voice both ways.
pub const BRAIN_RATE: u32 = 24_000;
/// 20 ms at 24 kHz.
const CHUNK_SAMPLES: usize = 480;

/// Linear resampler from `rate_in` to `rate_out`, mono. One instance per
/// audio stream; state carries across callbacks so the stream stays smooth.
struct Resampler {
    step: f64,
    /// Next output position in input samples, relative to `buf[0]`.
    pos: f64,
    buf: Vec<f32>,
}

impl Resampler {
    fn new(rate_in: u32, rate_out: u32) -> Self {
        Resampler {
            step: rate_in as f64 / rate_out.max(1) as f64,
            pos: 0.0,
            buf: Vec::new(),
        }
    }

    /// Feed input samples, push resampled output into `out`.
    fn push(&mut self, input: &[f32], out: &mut Vec<f32>) {
        self.buf.extend_from_slice(input);
        let last = self.buf.len().saturating_sub(1);
        while self.pos < last as f64 {
            let i = self.pos.floor() as usize;
            let frac = (self.pos - i as f64) as f32;
            let a = self.buf[i];
            let b = self.buf[i + 1];
            out.push(a + (b - a) * frac);
            self.pos += self.step;
        }
        // Keep one sample of overlap for interpolation across callbacks.
        let keep_from = (self.pos.floor() as usize).min(last);
        if keep_from > 0 {
            self.buf.drain(..keep_from);
            self.pos -= keep_from as f64;
        }
    }
}

fn mono_f32<T>(data: &[T], channels: usize) -> Vec<f32>
where
    T: Sample,
    f32: FromSample<T>,
{
    let channels = channels.max(1);
    data.chunks(channels)
        .map(|frame| {
            let sum: f32 = frame.iter().map(|&s| f32::from_sample(s)).sum();
            sum / frame.len() as f32
        })
        .collect()
}

fn clamp_i16(v: f32) -> i16 {
    (v.clamp(-1.0, 1.0) * i16::MAX as f32) as i16
}

/// Turn a microphone's device-rate frames into 20 ms PCM16 24 kHz chunks.
fn input_handler<T>(
    rate: u32,
    channels: usize,
    recording: Arc<AtomicBool>,
    mut on_chunk: impl FnMut(Vec<u8>) + Send + 'static,
) -> impl FnMut(&[T]) + Send + 'static
where
    T: SizedSample + Send + 'static,
    f32: FromSample<T>,
{
    let mut resampler = Resampler::new(rate, BRAIN_RATE);
    let mut pending: Vec<i16> = Vec::with_capacity(CHUNK_SAMPLES * 2);
    let mut mono = Vec::new();
    let mut out = Vec::new();
    move |data: &[T]| {
        if !recording.load(Ordering::Relaxed) || data.is_empty() {
            return;
        }
        mono.clear();
        out.clear();
        mono.extend(mono_f32(data, channels));
        resampler.push(&mono, &mut out);
        for &v in &out {
            pending.push(clamp_i16(v));
        }
        while pending.len() >= CHUNK_SAMPLES {
            let mut bytes = Vec::with_capacity(CHUNK_SAMPLES * 2);
            for s in pending.drain(..CHUNK_SAMPLES) {
                bytes.extend_from_slice(&s.to_le_bytes());
            }
            on_chunk(bytes);
        }
    }
}

fn build_input<T>(
    device: &cpal::Device,
    config: &StreamConfig,
    handler: impl FnMut(&[T]) + Send + 'static,
) -> Result<cpal::Stream, String>
where
    T: SizedSample + Send + 'static,
    f32: FromSample<T>,
{
    let err_fn = |e: cpal::Error| eprintln!("microphone stream error: {e}");
    let mut handler = handler;
    device
        .build_input_stream::<T, _, _>(
            *config,
            move |data: &[T], _: &cpal::InputCallbackInfo| handler(data),
            err_fn,
            None,
        )
        .map_err(|e| format!("microphone stream: {e}"))
}

/// The default microphone. The stream is built once and stays paused between
/// push-to-talk holds (`start` plays, `stop` pauses), so a hold starts at once.
pub struct Mic {
    stream: cpal::Stream,
    recording: Arc<AtomicBool>,
}

impl Mic {
    /// Build the default microphone stream, paused. `on_chunk` gets 20 ms
    /// PCM16 24 kHz mono chunks, little-endian.
    pub fn new<F>(on_chunk: F) -> Result<Mic, String>
    where
        F: FnMut(Vec<u8>) + Send + 'static,
    {
        let host = cpal::default_host();
        let device = host
            .default_input_device()
            .ok_or("no microphone found: connect one and restart Freefall")?;
        let supported = device.default_input_config().map_err(|e| format!("microphone: {e}"))?;
        let format = supported.sample_format();
        let config: StreamConfig = supported.config();
        let channels = config.channels as usize;
        let rate = config.sample_rate;
        let recording = Arc::new(AtomicBool::new(false));

        let stream = match format {
            SampleFormat::I16 => build_input::<i16>(
                &device,
                &config,
                input_handler::<i16>(rate, channels, recording.clone(), on_chunk),
            )?,
            SampleFormat::F32 => build_input::<f32>(
                &device,
                &config,
                input_handler::<f32>(rate, channels, recording.clone(), on_chunk),
            )?,
            SampleFormat::U16 => build_input::<u16>(
                &device,
                &config,
                input_handler::<u16>(rate, channels, recording.clone(), on_chunk),
            )?,
            SampleFormat::I32 => build_input::<i32>(
                &device,
                &config,
                input_handler::<i32>(rate, channels, recording.clone(), on_chunk),
            )?,
            SampleFormat::U32 => build_input::<u32>(
                &device,
                &config,
                input_handler::<u32>(rate, channels, recording.clone(), on_chunk),
            )?,
            other => return Err(format!("microphone sample format {other:?} is not supported")),
        };
        Ok(Mic { stream, recording })
    }

    /// Begin capturing (PTT held / Live on).
    pub fn start(&self) {
        self.recording.store(true, Ordering::SeqCst);
        let _ = self.stream.play();
    }

    /// Stop capturing; in-flight chunks are dropped by the callback.
    pub fn stop(&self) {
        self.recording.store(false, Ordering::SeqCst);
        let _ = self.stream.pause();
    }
}

/// Agent voice output (TTS / Live): plays PCM16 24 kHz mono chunks.
pub struct Player {
    _stream: cpal::Stream,
    queue: Arc<Mutex<VecDeque<f32>>>,
    out_rate: u32,
    resampler: Resampler,
}

impl Player {
    pub fn new() -> Result<Player, String> {
        let host = cpal::default_host();
        let device = host
            .default_output_device()
            .ok_or("no speaker found: connect one and restart Freefall")?;
        let supported = device.default_output_config().map_err(|e| format!("speaker: {e}"))?;
        let format = supported.sample_format();
        let config: StreamConfig = supported.config();
        let channels = config.channels;
        let out_rate = config.sample_rate;
        let queue: Arc<Mutex<VecDeque<f32>>> = Arc::new(Mutex::new(VecDeque::new()));
        let stream = match format {
            SampleFormat::F32 => build_output::<f32>(&device, &config, queue.clone())?,
            SampleFormat::I16 => build_output::<i16>(&device, &config, queue.clone())?,
            SampleFormat::U16 => build_output::<u16>(&device, &config, queue.clone())?,
            SampleFormat::I32 => build_output::<i32>(&device, &config, queue.clone())?,
            SampleFormat::U32 => build_output::<u32>(&device, &config, queue.clone())?,
            other => return Err(format!("speaker sample format {other:?} is not supported")),
        };
        stream.play().map_err(|e| format!("speaker: {e}"))?;
        let _ = channels;
        Ok(Player {
            _stream: stream,
            queue,
            out_rate,
            resampler: Resampler::new(BRAIN_RATE, out_rate),
        })
    }

    /// Queue one `voice_out` chunk (PCM16 24 kHz mono, little-endian).
    pub fn push_pcm(&mut self, pcm: &[u8]) {
        let mut input = Vec::with_capacity(pcm.len() / 2);
        for pair in pcm.chunks_exact(2) {
            let s = i16::from_le_bytes([pair[0], pair[1]]);
            input.push(s as f32 / i16::MAX as f32);
        }
        let mut out = Vec::new();
        self.resampler.push(&input, &mut out);
        if let Ok(mut q) = self.queue.lock() {
            // Never lag behind by more than 8 s of speech: drop the oldest.
            let max_len = self.out_rate as usize * 8;
            q.extend(out);
            while q.len() > max_len {
                q.pop_front();
            }
        }
    }

    /// Silence now (Esc, stop, a new push to talk).
    pub fn stop(&self) {
        if let Ok(mut q) = self.queue.lock() {
            q.clear();
        }
    }
}

fn build_output<T>(
    device: &cpal::Device,
    config: &StreamConfig,
    queue: Arc<Mutex<VecDeque<f32>>>,
) -> Result<cpal::Stream, String>
where
    T: SizedSample + FromSample<f32>,
{
    let channels = config.channels.max(1) as usize;
    let err_fn = |e: cpal::Error| eprintln!("speaker stream error: {e}");
    device
        .build_output_stream::<T, _, _>(
            *config,
            move |data: &mut [T], _: &cpal::OutputCallbackInfo| {
                let mut q = queue.lock().unwrap_or_else(|e| e.into_inner());
                for frame in data.chunks_mut(channels) {
                    let v = q.pop_front().unwrap_or(0.0);
                    let s: T = T::from_sample(v);
                    for out in frame.iter_mut() {
                        *out = s;
                    }
                }
            },
            err_fn,
            None,
        )
        .map_err(|e| format!("speaker stream: {e}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn resampler_doubles_and_halves_without_jumps() {
        let mut up = Resampler::new(24_000, 48_000);
        let mut out = Vec::new();
        up.push(&[0.0, 1.0, 2.0, 3.0], &mut out);
        up.push(&[4.0, 5.0, 6.0, 7.0], &mut out);
        // About two output samples per input sample.
        assert!((out.len() as i64 - 15).abs() <= 2, "len {}", out.len());
        assert!(out.windows(2).all(|w| w[1] >= w[0]), "monotonic: {out:?}");
        let mut down = Resampler::new(48_000, 24_000);
        let mut out = Vec::new();
        down.push(&[0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0], &mut out);
        assert!((out.len() as i64 - 3).abs() <= 1, "len {}", out.len());
    }
}
