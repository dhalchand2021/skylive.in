//! The microphone for Live mode, through PipeWire (Linux, `pipewire` feature).
//!
//! A separate, normal PipeWire connection (not the portal's screen remote)
//! captures the desktop's default audio input. PipeWire converts to the
//! format the brain takes: signed 16-bit little-endian, 24 kHz, mono. The
//! negotiated format is checked, and audio that does not match is refused
//! rather than sent mislabelled. The capture callback only copies bytes into
//! a bounded queue and never blocks.
//!
//! Needs a real microphone and PipeWire session to run; the chunking and the
//! queue it feeds are tested without one (see `audio.rs`).

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, mpsc};
use std::time::Duration;

use pipewire as pw;
use pw::properties::properties;
use pw::spa;
use pw::spa::param::audio::{AudioFormat, AudioInfoRaw};
use pw::spa::param::format::{MediaSubtype, MediaType};
use pw::spa::param::format_utils;
use pw::spa::pod::Pod;

use crate::audio::{self, AudioSource, ChunkReceiver, PcmChunker, QUEUE_CHUNKS, SAMPLE_RATE};

/// How long the first usable buffer may take.
const START_TIMEOUT: Duration = Duration::from_secs(5);
/// Longest quiet gap in delivered buffers (even silence arrives as buffers).
const AUDIO_GAP: Duration = Duration::from_secs(10);
const NO_MIC: &str = "No usable microphone. Check the default input device and the microphone permission.";

pub struct PipeWireMic {
    rx: ChunkReceiver,
    /// Set by the worker when the stream failed, was refused, or the loop ended.
    failed: Arc<AtomicBool>,
    /// When audio last arrived; a long gap means the input is gone or paused.
    last_audio: std::time::Instant,
    stop: pw::channel::Sender<()>,
    worker: Option<std::thread::JoinHandle<()>>,
}

impl AudioSource for PipeWireMic {
    fn try_chunk(&mut self) -> Result<Option<Vec<u8>>, String> {
        // A failure beats any audio still queued: nothing buffered is sent after it.
        if self.failed.load(Ordering::SeqCst) {
            return Err("the microphone stopped".into());
        }
        match self.rx.try_recv()? {
            Some(chunk) => {
                self.last_audio = std::time::Instant::now();
                Ok(Some(chunk))
            }
            None if self.last_audio.elapsed() > AUDIO_GAP => Err("the microphone stopped delivering audio".into()),
            None => Ok(None),
        }
    }
}

impl Drop for PipeWireMic {
    fn drop(&mut self) {
        let _ = self.stop.send(());
        if let Some(worker) = self.worker.take() {
            let _ = worker.join();
        }
    }
}

struct Capture {
    format: AudioInfoRaw,
    /// True only after a Format param parsed to exactly S16LE 24 kHz mono.
    accepted: bool,
    failed: Arc<AtomicBool>,
    chunker: PcmChunker,
    queue: audio::ChunkQueue,
    ready: Option<mpsc::Sender<Result<(), String>>>,
}

impl PipeWireMic {
    /// Open the default input and wait for the first valid buffer.
    pub fn start() -> Result<PipeWireMic, String> {
        let (queue, rx) = audio::chunk_queue(QUEUE_CHUNKS);
        let (stop, stop_rx) = pw::channel::channel::<()>();
        let (ready_tx, ready_rx) = mpsc::channel::<Result<(), String>>();
        let failed = Arc::new(AtomicBool::new(false));
        let worker_failed = failed.clone();
        let worker = std::thread::Builder::new()
            .name("freefall-microphone".into())
            .spawn(move || {
                let fail = |tx: &mpsc::Sender<Result<(), String>>, e: &dyn std::fmt::Display| {
                    let _ = tx.send(Err(format!("pipewire: {e}")));
                };
                pw::init();
                let mainloop = match pw::main_loop::MainLoopRc::new(None) {
                    Ok(m) => m,
                    Err(e) => return fail(&ready_tx, &e),
                };
                let context = match pw::context::ContextRc::new(&mainloop, None) {
                    Ok(c) => c,
                    Err(e) => return fail(&ready_tx, &e),
                };
                let core = match context.connect_rc(None) {
                    Ok(c) => c,
                    Err(e) => return fail(&ready_tx, &e),
                };
                // No target object: the session manager picks the default input.
                let stream = match pw::stream::StreamBox::new(
                    &core,
                    "freefall-microphone",
                    properties! {
                        *pw::keys::MEDIA_TYPE => "Audio",
                        *pw::keys::MEDIA_CATEGORY => "Capture",
                        *pw::keys::MEDIA_ROLE => "Communication",
                    },
                ) {
                    Ok(s) => s,
                    Err(e) => return fail(&ready_tx, &e),
                };
                let quit = mainloop.clone();
                let state_ready = ready_tx.clone();
                let state_failed = worker_failed.clone();
                let listener = stream
                    .add_local_listener_with_user_data(Capture {
                        format: AudioInfoRaw::default(),
                        accepted: false,
                        failed: worker_failed.clone(),
                        chunker: PcmChunker::default(),
                        queue,
                        ready: Some(ready_tx.clone()),
                    })
                    .state_changed(move |_, _, _, new| {
                        if matches!(
                            new,
                            pw::stream::StreamState::Error(_) | pw::stream::StreamState::Unconnected
                        ) {
                            state_failed.store(true, Ordering::SeqCst);
                            let _ = state_ready.send(Err(NO_MIC.into()));
                            quit.quit();
                        }
                    })
                    .param_changed(|_, c, id, param| {
                        if id != spa::param::ParamType::Format.as_raw() {
                            return;
                        }
                        // Every Format notification starts from nothing: no inherited acceptance.
                        c.accepted = false;
                        c.format = AudioInfoRaw::default();
                        let Some(param) = param else { return };
                        let refuse = |c: &mut Capture, why: &str| {
                            c.accepted = false;
                            c.failed.store(true, Ordering::SeqCst);
                            if let Some(tx) = c.ready.take() {
                                let _ = tx.send(Err(why.into()));
                            }
                        };
                        match format_utils::parse_format(param) {
                            Ok((MediaType::Audio, MediaSubtype::Raw)) => {}
                            _ => return refuse(c, "the microphone offered a format that is not raw audio"),
                        }
                        if c.format.parse(param).is_err() {
                            return refuse(c, "the microphone format could not be read");
                        }
                        if c.format.format() != AudioFormat::S16LE
                            || c.format.rate() != SAMPLE_RATE
                            || c.format.channels() != 1
                        {
                            return refuse(c, "the microphone did not negotiate 16-bit 24 kHz mono audio");
                        }
                        c.accepted = true;
                    })
                    .process(|stream, c| {
                        let Some(mut buffer) = stream.dequeue_buffer() else {
                            return;
                        };
                        // Nothing is read until a Format param proved S16LE 24 kHz mono.
                        if !c.accepted {
                            return;
                        }
                        let datas = buffer.datas_mut();
                        let Some(d) = datas.first_mut() else { return };
                        let (offset, size) = {
                            let chunk = d.chunk();
                            (chunk.offset(), chunk.size())
                        };
                        let Some(bytes) = d.data() else { return };
                        let Ok(pcm) = audio::valid_region(bytes, offset, size) else {
                            return;
                        };
                        if let Some(tx) = c.ready.take() {
                            let _ = tx.send(Ok(()));
                        }
                        for chunk in c.chunker.push(pcm) {
                            c.queue.offer(chunk);
                        }
                    })
                    .register();
                let _listener = match listener {
                    Ok(l) => l,
                    Err(e) => return fail(&ready_tx, &e),
                };
                let mut info = AudioInfoRaw::new();
                info.set_format(AudioFormat::S16LE);
                info.set_rate(SAMPLE_RATE);
                info.set_channels(1);
                let obj = spa::pod::Object {
                    type_: spa::utils::SpaTypes::ObjectParamFormat.as_raw(),
                    id: spa::param::ParamType::EnumFormat.as_raw(),
                    properties: info.into(),
                };
                let values: Vec<u8> = match spa::pod::serialize::PodSerializer::serialize(
                    std::io::Cursor::new(Vec::new()),
                    &spa::pod::Value::Object(obj),
                ) {
                    Ok(v) => v.0.into_inner(),
                    Err(_) => {
                        let _ = ready_tx.send(Err("pipewire: format pod".into()));
                        return;
                    }
                };
                let Some(pod) = Pod::from_bytes(&values) else {
                    let _ = ready_tx.send(Err("pipewire: format pod".into()));
                    return;
                };
                let mut params = [pod];
                if let Err(e) = stream.connect(
                    spa::utils::Direction::Input,
                    None,
                    pw::stream::StreamFlags::AUTOCONNECT | pw::stream::StreamFlags::MAP_BUFFERS,
                    &mut params,
                ) {
                    return fail(&ready_tx, &e);
                }
                let quit = mainloop.clone();
                let _stop = stop_rx.attach(mainloop.loop_(), move |_| quit.quit());
                mainloop.run();
                // The loop ended: by our stop (the owner is dropping us) or by a failure.
                worker_failed.store(true, Ordering::SeqCst);
            })
            .map_err(|e| format!("microphone thread: {e}"))?;
        let mut mic = PipeWireMic {
            rx,
            failed,
            last_audio: std::time::Instant::now(),
            stop,
            worker: Some(worker),
        };
        // On a failure the Drop of `mic` stops and joins the worker.
        match ready_rx.recv_timeout(START_TIMEOUT) {
            Ok(Ok(())) => Ok(mic),
            Ok(Err(e)) => {
                mic.shutdown();
                Err(e)
            }
            Err(_) => {
                mic.shutdown();
                Err(NO_MIC.into())
            }
        }
    }

    fn shutdown(&mut self) {
        let _ = self.stop.send(());
        if let Some(worker) = self.worker.take() {
            let _ = worker.join();
        }
    }
}
