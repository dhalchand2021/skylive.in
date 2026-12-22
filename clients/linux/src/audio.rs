//! Microphone audio for Live mode: fixed-size PCM16 chunks.
//!
//! The brain takes PCM16 little-endian mono at 24 kHz. A capture callback
//! hands over buffers of any size; [`PcmChunker`] cuts them into 20 ms chunks
//! and keeps the remainder for the next buffer. Pure Rust, so it is tested on
//! any OS with synthetic samples.

use std::sync::mpsc::{Receiver, SyncSender, TrySendError, sync_channel};

pub const SAMPLE_RATE: u32 = 24_000;
pub const CHUNK_SAMPLES: usize = 480; // 20 ms
pub const CHUNK_BYTES: usize = CHUNK_SAMPLES * 2;
/// Chunks the queue holds before the oldest data is dropped (200 ms).
pub const QUEUE_CHUNKS: usize = 10;

/// Where microphone chunks come from. A fake one feeds tests.
pub trait AudioSource {
    /// The next 20 ms chunk, or `None` when none is ready. An error ends the
    /// Live session (the microphone is gone).
    fn try_chunk(&mut self) -> Result<Option<Vec<u8>>, String>;
}

#[derive(Default)]
pub struct PcmChunker {
    pending: Vec<u8>,
}

impl PcmChunker {
    /// Take `bytes` of PCM16 (whole samples only) and return every complete chunk.
    pub fn push(&mut self, bytes: &[u8]) -> Vec<Vec<u8>> {
        // An odd trailing byte is half a sample: keep it for the next buffer.
        self.pending.extend_from_slice(bytes);
        let mut out = Vec::new();
        while self.pending.len() >= CHUNK_BYTES {
            out.push(self.pending.drain(..CHUNK_BYTES).collect());
        }
        out
    }

    /// Bytes held back (less than one chunk).
    pub fn pending(&self) -> usize {
        self.pending.len()
    }

    /// Forget a partial chunk (shutdown).
    pub fn clear(&mut self) {
        self.pending.clear();
    }
}

/// A bounded queue of chunks between the capture thread and the session loop.
/// A full queue drops the new chunk and counts it; the capture callback never blocks.
pub struct ChunkQueue {
    tx: SyncSender<Vec<u8>>,
    dropped: std::sync::Arc<std::sync::atomic::AtomicU64>,
}

pub struct ChunkReceiver {
    rx: Receiver<Vec<u8>>,
    dropped: std::sync::Arc<std::sync::atomic::AtomicU64>,
}

pub fn chunk_queue(capacity: usize) -> (ChunkQueue, ChunkReceiver) {
    let (tx, rx) = sync_channel(capacity);
    let dropped = std::sync::Arc::new(std::sync::atomic::AtomicU64::new(0));
    (
        ChunkQueue {
            tx,
            dropped: dropped.clone(),
        },
        ChunkReceiver { rx, dropped },
    )
}

impl ChunkQueue {
    /// Queue a chunk without blocking. False when the queue was full or closed.
    pub fn offer(&self, chunk: Vec<u8>) -> bool {
        match self.tx.try_send(chunk) {
            Ok(()) => true,
            Err(TrySendError::Full(_)) => {
                self.dropped.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
                false
            }
            Err(TrySendError::Disconnected(_)) => false,
        }
    }
}

impl ChunkReceiver {
    pub fn try_recv(&self) -> Result<Option<Vec<u8>>, String> {
        match self.rx.try_recv() {
            Ok(c) => Ok(Some(c)),
            Err(std::sync::mpsc::TryRecvError::Empty) => Ok(None),
            Err(std::sync::mpsc::TryRecvError::Disconnected) => Err("the microphone stopped".into()),
        }
    }

    pub fn dropped(&self) -> u64 {
        self.dropped.load(std::sync::atomic::Ordering::Relaxed)
    }
}

/// Validate one mapped capture buffer: `offset` and `size` describe the valid
/// bytes inside `data`. Returns those bytes, trimmed to whole 16-bit samples.
pub fn valid_region(data: &[u8], offset: u32, size: u32) -> Result<&[u8], String> {
    let start = offset as usize;
    let end = start
        .checked_add(size as usize)
        .ok_or_else(|| "audio buffer bounds overflow".to_string())?;
    let bytes = data
        .get(start..end)
        .ok_or_else(|| "audio buffer bounds outside the mapped data".to_string())?;
    // Whole 16-bit samples only, starting on a sample boundary; an empty buffer is not audio.
    if bytes.is_empty() || start % 2 != 0 || bytes.len() % 2 != 0 {
        return Err("audio buffer is empty or not whole 16-bit samples".into());
    }
    Ok(bytes)
}

/// Synthetic microphone for tests and `--fake`: a 440 Hz tone for
/// `voiced_ms`, then zero samples for `silence_ms`, repeated `repeat` times.
pub struct SyntheticMic {
    chunks: std::collections::VecDeque<Vec<u8>>,
}

impl SyntheticMic {
    pub fn utterances(voiced_ms: u32, silence_ms: u32, repeat: u32) -> Self {
        let mut chunks = std::collections::VecDeque::new();
        let mut n: u64 = 0;
        for _ in 0..repeat {
            for _ in 0..(voiced_ms / 20) {
                let mut c = Vec::with_capacity(CHUNK_BYTES);
                for _ in 0..CHUNK_SAMPLES {
                    let phase = 2.0 * std::f64::consts::PI * 440.0 * (n as f64) / f64::from(SAMPLE_RATE);
                    c.extend_from_slice(&((phase.sin() * 8000.0) as i16).to_le_bytes());
                    n += 1;
                }
                chunks.push_back(c);
            }
            for _ in 0..(silence_ms / 20) {
                chunks.push_back(vec![0; CHUNK_BYTES]);
            }
        }
        SyntheticMic { chunks }
    }
}

impl AudioSource for SyntheticMic {
    fn try_chunk(&mut self) -> Result<Option<Vec<u8>>, String> {
        Ok(self.chunks.pop_front())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn samples(values: &[i16]) -> Vec<u8> {
        values.iter().flat_map(|v| v.to_le_bytes()).collect()
    }

    #[test]
    fn chunks_exactly_twenty_milliseconds() {
        let mut c = PcmChunker::default();
        let out = c.push(&vec![0u8; CHUNK_BYTES]);
        assert_eq!(out.len(), 1);
        assert_eq!(out[0].len(), CHUNK_BYTES);
        assert_eq!(CHUNK_SAMPLES as u32 * 1000 / SAMPLE_RATE, 20);
    }

    #[test]
    fn partial_buffers_survive_callbacks() {
        let mut c = PcmChunker::default();
        assert!(c.push(&vec![1u8; 500]).is_empty());
        assert_eq!(c.pending(), 500);
        let out = c.push(&vec![2u8; 500]);
        assert_eq!(out.len(), 1);
        assert_eq!(&out[0][..500], &vec![1u8; 500][..]);
        assert_eq!(&out[0][500..], &vec![2u8; 460][..]);
        assert_eq!(c.pending(), 40);
    }

    #[test]
    fn large_buffer_produces_multiple_chunks() {
        let mut c = PcmChunker::default();
        let out = c.push(&vec![0u8; CHUNK_BYTES * 3 + 10]);
        assert_eq!(out.len(), 3);
        assert_eq!(c.pending(), 10);
    }

    #[test]
    fn preserves_pcm16_little_endian() {
        let mut c = PcmChunker::default();
        let mut data = samples(&[-2, -1, 0, 1, 258]);
        data.resize(CHUNK_BYTES, 0);
        let out = c.push(&data);
        assert_eq!(&out[0][..10], &[0xFE, 0xFF, 0xFF, 0xFF, 0, 0, 1, 0, 2, 1]);
    }

    #[test]
    fn silence_is_forwarded() {
        let mut c = PcmChunker::default();
        let out = c.push(&vec![0u8; CHUNK_BYTES]);
        assert!(out[0].iter().all(|b| *b == 0), "silence is normal audio");
    }

    #[test]
    fn honors_chunk_offset_and_size() {
        let data: Vec<u8> = (0..16u8).collect();
        assert_eq!(valid_region(&data, 4, 6).unwrap(), &[4, 5, 6, 7, 8, 9]);
        assert!(valid_region(&data, 4, 5).is_err(), "half a sample is refused");
        assert!(valid_region(&data, 3, 4).is_err(), "an odd start is refused");
    }

    #[test]
    fn rejects_invalid_buffer_bounds() {
        let data = [0u8; 8];
        assert!(valid_region(&data, 4, 8).is_err());
        assert!(valid_region(&data, u32::MAX, 8).is_err());
        assert!(valid_region(&data, 9, 0).is_err());
        assert!(valid_region(&data, 8, 0).is_err(), "an empty buffer is not audio");
    }

    #[test]
    fn bounded_queue_drops_without_blocking() {
        let (q, r) = chunk_queue(2);
        assert!(q.offer(vec![1]) && q.offer(vec![2]));
        assert!(!q.offer(vec![3]), "a full queue drops, never blocks");
        assert_eq!(r.dropped(), 1);
        assert_eq!(r.try_recv().unwrap(), Some(vec![1]));
        assert_eq!(r.try_recv().unwrap(), Some(vec![2]));
        assert_eq!(r.try_recv().unwrap(), None);
        drop(q);
        assert!(r.try_recv().is_err(), "a closed queue is a lost microphone");
    }

    #[test]
    fn shutdown_discards_partial_audio() {
        let mut c = PcmChunker::default();
        c.push(&[1, 2, 3]);
        c.clear();
        assert_eq!(c.pending(), 0);
    }

    #[test]
    fn synthetic_mic_is_voiced_then_silent() {
        let mut mic = SyntheticMic::utterances(40, 40, 2);
        let mut all = Vec::new();
        while let Some(c) = mic.try_chunk().unwrap() {
            assert_eq!(c.len(), CHUNK_BYTES);
            all.push(c);
        }
        assert_eq!(all.len(), 8);
        assert!(all[0].iter().any(|b| *b != 0), "voiced");
        assert!(all[2].iter().all(|b| *b == 0), "silent");
    }
}
