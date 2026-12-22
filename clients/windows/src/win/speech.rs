//! Spoken replies on Windows: the on-device SAPI voice (the default:
//! nothing leaves this PC, no key) or OpenAI's cloud voice, streamed as
//! PCM16 24 kHz mono and played through WinMM waveOut. Without a saved
//! OpenAI key the on-device voice speaks instead.
//!
//! A worker thread owns both voices: it queues lines in order, stops at
//! once when the talk key, Esc or a stop silences Freefall, and falls back
//! to the on-device voice when the cloud voice fails before playing.

use std::collections::VecDeque;
use std::ffi::c_void;
use std::mem::size_of;
use std::ptr::null_mut;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, Receiver, RecvTimeoutError, Sender};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

use freefall_client_core::backend::Speech;
use freefall_client_core::voice::CLOUD_VOICES;
use windows::Win32::Foundation::WAIT_OBJECT_0;
use windows::Win32::Media::Audio::{
    CALLBACK_NULL, HWAVEOUT, WAVE_FORMAT_PCM, WAVE_MAPPER, WAVEFORMATEX, WAVEHDR, WHDR_DONE, waveOutClose, waveOutOpen,
    waveOutPrepareHeader, waveOutReset, waveOutUnprepareHeader, waveOutWrite,
};
use windows::Win32::Media::Speech::{
    ISpObjectToken, ISpVoice, SPF_ASYNC, SPF_IS_NOT_XML, SPF_PURGEBEFORESPEAK, SpObjectToken, SpVoice,
};
use windows::Win32::Networking::WinHttp::{
    WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY, WINHTTP_FLAG_SECURE, WINHTTP_QUERY_FLAG_NUMBER, WINHTTP_QUERY_STATUS_CODE,
    WinHttpCloseHandle, WinHttpConnect, WinHttpOpen, WinHttpOpenRequest, WinHttpQueryDataAvailable,
    WinHttpQueryHeaders, WinHttpReadData, WinHttpReceiveResponse, WinHttpSendRequest, WinHttpSetTimeouts,
};
use windows::Win32::System::Com::{CLSCTX_ALL, COINIT_MULTITHREADED, CoCreateInstance, CoInitializeEx};
use windows::Win32::System::Threading::WaitForSingleObject;
use windows::core::{PCWSTR, PSTR};

use crate::tray::{Settings, TEST_REPLY_TEXT, VoiceEngine};

const SAMPLE_RATE: u32 = 24_000;
/// The WinMM success code (mmsyserr.h).
const MMSYSERR_NOERROR: u32 = 0;
/// 100 ms of PCM16 at 24 kHz: the pieces the cloud voice streams to the
/// player (the same as the macOS client).
const CHUNK_BYTES: usize = 4_800;
const OPENAI_MODEL: &str = "gpt-4o-mini-tts";
const HTTP_TIMEOUT_MS: i32 = 20_000;

enum Job {
    Configure {
        engine: VoiceEngine,
        voice: String,
        key: Option<String>,
    },
    Speak(String),
    Stop,
    Shutdown,
}

enum CloudMsg {
    Chunk { generation: u64, pcm: Vec<u8> },
    Done { generation: u64 },
    Failed { generation: u64 },
}

fn wide(text: &str) -> Vec<u16> {
    text.encode_utf16().chain(std::iter::once(0)).collect()
}

/// The reply voice. While spoken replies are off nothing calls `speak`
/// (the session only calls `configure`); "Play a test reply" calls it
/// directly.
pub struct WinSpeech {
    tx: Option<Sender<Job>>,
    worker: Option<JoinHandle<()>>,
    busy: Arc<AtomicBool>,
}

impl Default for WinSpeech {
    fn default() -> Self {
        WinSpeech::new()
    }
}

impl WinSpeech {
    pub fn new() -> Self {
        let (jobs_tx, jobs_rx) = mpsc::channel();
        let (cloud_tx, cloud_rx) = mpsc::channel();
        let busy = Arc::new(AtomicBool::new(false));
        let worker_busy = Arc::clone(&busy);
        let worker = thread::Builder::new()
            .name("freefall-speech".into())
            .spawn(move || {
                let w = Worker {
                    jobs: jobs_rx,
                    cloud_rx,
                    cloud_tx,
                    engine: VoiceEngine::System,
                    voice: String::new(),
                    key: None,
                    sapi: None,
                    sapi_voice: String::new(),
                    generation: 0,
                    cloud_cancel: None,
                    cloud_active: false,
                    cloud_played: false,
                    cloud_text: String::new(),
                    player: None,
                    busy: worker_busy,
                };
                w.run();
            })
            .ok();
        WinSpeech {
            tx: worker.as_ref().map(|_| jobs_tx),
            worker,
            busy,
        }
    }

    /// Wait until the queued lines finish (setup's "Play a test reply"),
    /// at most `timeout`. Stop still silences it from another thread.
    pub fn wait(&self, timeout: Duration) {
        let start = Instant::now();
        // Let the worker pick up the line just queued.
        thread::sleep(Duration::from_millis(80));
        while self.busy.load(Ordering::SeqCst) && start.elapsed() < timeout {
            thread::sleep(Duration::from_millis(20));
        }
    }
}

impl Speech for WinSpeech {
    fn available(&self) -> bool {
        self.tx.is_some()
    }

    fn configure(&mut self, _enabled: bool, engine: &str, voice: &str) {
        let engine = VoiceEngine::parse(engine).unwrap_or(VoiceEngine::System);
        // The key is read when the session is made (the brain's child only
        // gets the saved keys anyway); never logged or spoken back.
        let key = crate::credentials::read("OPENAI_API_KEY")
            .map(|k| k.trim().chars().filter(|c| !c.is_control()).collect::<String>())
            .filter(|k| !k.is_empty());
        if let Some(tx) = &self.tx {
            let _ = tx.send(Job::Configure {
                engine,
                voice: voice.trim().to_string(),
                key,
            });
        }
    }

    fn speak(&mut self, text: &str) {
        if text.trim().is_empty() {
            return;
        }
        if let Some(tx) = &self.tx {
            self.busy.store(true, Ordering::SeqCst);
            let _ = tx.send(Job::Speak(text.to_string()));
        }
    }

    fn stop(&mut self) {
        if let Some(tx) = &self.tx {
            let _ = tx.send(Job::Stop);
        }
    }
}

impl Drop for WinSpeech {
    fn drop(&mut self) {
        if let Some(tx) = &self.tx {
            let _ = tx.send(Job::Shutdown);
        }
        if let Some(worker) = self.worker.take() {
            let _ = worker.join();
        }
    }
}

/// Speak one line now, whatever the spoken-replies setting: setup's "Play
/// a test reply". Works during first-run setup, before any session exists.
pub fn play_once(settings: &Settings) -> Result<(), String> {
    let mut speech = WinSpeech::new();
    if !speech.available() {
        return Err("Speech is not available on this PC.".into());
    }
    speech.configure(true, settings.voice_engine.as_str(), &settings.voice_name);
    speech.speak(TEST_REPLY_TEXT);
    speech.wait(Duration::from_secs(60));
    Ok(())
}

// ------------------------------------------------------------------ worker

struct Worker {
    jobs: Receiver<Job>,
    cloud_rx: Receiver<CloudMsg>,
    cloud_tx: Sender<CloudMsg>,
    engine: VoiceEngine,
    voice: String,
    key: Option<String>,
    sapi: Option<ISpVoice>,
    sapi_voice: String,
    generation: u64,
    cloud_cancel: Option<Arc<AtomicBool>>,
    cloud_active: bool,
    cloud_played: bool,
    cloud_text: String,
    player: Option<Player>,
    busy: Arc<AtomicBool>,
}

impl Worker {
    fn run(mut self) {
        // SAFETY: COM in this thread only; the worker thread owns the voice.
        unsafe {
            let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
        }
        loop {
            self.drain_cloud();
            match self.jobs.recv_timeout(Duration::from_millis(15)) {
                Ok(Job::Configure { engine, voice, key }) => {
                    self.stop_all();
                    self.engine = engine;
                    self.voice = voice;
                    self.key = key;
                    // The voice is opened again (or not) when needed.
                    self.sapi = None;
                    self.sapi_voice.clear();
                }
                Ok(Job::Speak(text)) => self.speak(text),
                Ok(Job::Stop) => self.stop_all(),
                Ok(Job::Shutdown) => {
                    self.stop_all();
                    break;
                }
                Err(RecvTimeoutError::Timeout) => {}
                Err(RecvTimeoutError::Disconnected) => {
                    self.stop_all();
                    break;
                }
            }
            self.drain_cloud();
            self.update_busy();
        }
    }

    fn update_busy(&mut self) {
        if let Some(player) = self.player.as_mut() {
            let still_playing = player.playing();
            if !still_playing && !self.cloud_active {
                self.player = None;
            }
        }
        let playing = self.cloud_active || self.player.is_some();
        let speaking = self.sapi_speaking();
        self.busy.store(playing || speaking, Ordering::SeqCst);
    }

    fn sapi_speaking(&self) -> bool {
        let Some(voice) = self.sapi.as_ref() else {
            return false;
        };
        let event = unsafe { voice.SpeakCompleteEvent() };
        if event.0.is_null() {
            return false;
        }
        // SAFETY: the event belongs to the voice; 0 waits not at all.
        unsafe { WaitForSingleObject(event, 0) != WAIT_OBJECT_0 }
    }

    fn speak(&mut self, text: String) {
        self.stop_all();
        let text = text.trim().to_string();
        if text.is_empty() {
            return;
        }
        let cloud = self.engine == VoiceEngine::OpenAi && self.key.is_some();
        if cloud {
            let key = self.key.clone().unwrap_or_default();
            let voice = if CLOUD_VOICES.contains(&self.voice.as_str()) {
                self.voice.clone()
            } else {
                "alloy".to_string()
            };
            let generation = self.generation;
            let cancel = Arc::new(AtomicBool::new(false));
            self.cloud_cancel = Some(Arc::clone(&cancel));
            self.cloud_active = true;
            self.cloud_played = false;
            self.cloud_text = text.clone();
            let tx = self.cloud_tx.clone();
            // At most 4000 characters, as the macOS client sends.
            let input: String = text.chars().take(4000).collect();
            let spawned = thread::Builder::new().name("freefall-tts".into()).spawn(move || {
                cloud_fetch(generation, &tx, &cancel, &key, &voice, &input);
            });
            if spawned.is_err() {
                self.cloud_active = false;
                self.cloud_cancel = None;
                self.speak_local(&text);
            }
            self.busy.store(true, Ordering::SeqCst);
        } else {
            self.speak_local(&text);
            self.busy.store(true, Ordering::SeqCst);
        }
    }

    fn drain_cloud(&mut self) {
        while let Ok(msg) = self.cloud_rx.try_recv() {
            match msg {
                CloudMsg::Chunk { generation, pcm } => {
                    if generation != self.generation || !self.cloud_active {
                        continue;
                    }
                    if self.player.is_none() {
                        self.player = Player::open().ok();
                    }
                    if let Some(player) = self.player.as_mut()
                        && player.push(&pcm)
                    {
                        self.cloud_played = true;
                    }
                }
                CloudMsg::Done { generation } => {
                    if generation == self.generation {
                        self.cloud_active = false;
                    }
                }
                CloudMsg::Failed { generation } => {
                    if generation == self.generation {
                        let played = self.cloud_played;
                        let text = self.cloud_text.clone();
                        self.cloud_active = false;
                        self.cloud_cancel = None;
                        // Whatever played of the cloud voice is dropped; if
                        // nothing played yet, the on-device voice speaks.
                        self.player = None;
                        if !played && !text.is_empty() {
                            self.speak_local(&text);
                        }
                    }
                }
            }
        }
    }

    fn speak_local(&mut self, text: &str) {
        let Some(voice) = self.sapi() else {
            return;
        };
        let words = wide(text.trim());
        // SAFETY: the wide string outlives the call; SPF_ASYNC queues the
        // line after any still queued, read as plain text (never XML).
        unsafe {
            let _ = voice.Speak(PCWSTR(words.as_ptr()), (SPF_ASYNC.0 | SPF_IS_NOT_XML.0) as u32, None);
        }
    }

    fn sapi(&mut self) -> Option<ISpVoice> {
        if let Some(voice) = &self.sapi {
            return Some(voice.clone());
        }
        let voice: ISpVoice = unsafe { CoCreateInstance(&SpVoice, None, CLSCTX_ALL) }.ok()?;
        // SAFETY: the voice belongs to this thread; 100 % volume, normal rate.
        unsafe {
            let _ = voice.SetVolume(100);
            let _ = voice.SetRate(0);
        }
        let chosen = self.voice.trim().to_string();
        if !chosen.is_empty() {
            apply_voice(&voice, &chosen);
        }
        self.sapi_voice = chosen;
        self.sapi = Some(voice.clone());
        Some(voice)
    }

    fn stop_all(&mut self) {
        if let Some(cancel) = self.cloud_cancel.take() {
            cancel.store(true, Ordering::SeqCst);
        }
        self.generation += 1;
        self.cloud_active = false;
        self.cloud_played = false;
        self.cloud_text.clear();
        self.player = None;
        if let Some(voice) = self.sapi.as_ref() {
            // SAFETY: purge every queued line and stop at once (no text).
            unsafe {
                let _ = voice.Speak(PCWSTR::null(), (SPF_ASYNC.0 | SPF_PURGEBEFORESPEAK.0) as u32, None);
            }
        }
    }
}

/// Pick the SAPI voice token `chosen` names (its token id or display
/// name). A voice that vanished leaves the system default.
fn apply_voice(voice: &ISpVoice, chosen: &str) {
    let Some((id, _)) = super::audio::local_voices()
        .into_iter()
        .find(|(id, name)| id == chosen || name == chosen)
    else {
        return;
    };
    let category = match id.rfind("\\Tokens\\") {
        Some(i) => id[..i].to_string(),
        None => "HKEY_LOCAL_MACHINE\\SOFTWARE\\Microsoft\\Speech\\Voices".to_string(),
    };
    let token: ISpObjectToken = match unsafe { CoCreateInstance(&SpObjectToken, None, CLSCTX_ALL) } {
        Ok(t) => t,
        Err(_) => return,
    };
    let category_w = wide(&category);
    let id_w = wide(&id);
    // SAFETY: the wide strings outlive the calls; the token is ours.
    let set = unsafe { token.SetId(PCWSTR(category_w.as_ptr()), PCWSTR(id_w.as_ptr()), false) };
    if set.is_ok() {
        // SAFETY: the token names an installed voice on this PC.
        unsafe {
            let _ = voice.SetVoice(&token);
        }
    }
}

// ------------------------------------------------------------------ cloud voice

struct WinHttpHandle(*mut c_void);

impl Drop for WinHttpHandle {
    fn drop(&mut self) {
        if !self.0.is_null() {
            // SAFETY: the handle came from WinHTTP and is closed once.
            unsafe {
                let _ = WinHttpCloseHandle(self.0);
            }
        }
    }
}

fn cloud_fetch(generation: u64, tx: &Sender<CloudMsg>, cancel: &AtomicBool, key: &str, voice: &str, text: &str) {
    if cloud_stream(tx, generation, cancel, key, voice, text).is_err() && !cancel.load(Ordering::SeqCst) {
        let _ = tx.send(CloudMsg::Failed { generation });
    } else if !cancel.load(Ordering::SeqCst) {
        let _ = tx.send(CloudMsg::Done { generation });
    }
}

fn cloud_stream(
    tx: &Sender<CloudMsg>,
    generation: u64,
    cancel: &AtomicBool,
    key: &str,
    voice: &str,
    text: &str,
) -> Result<(), String> {
    let body = serde_json::json!({
        "model": OPENAI_MODEL,
        "input": text,
        "voice": voice,
        "response_format": "pcm",
        "speed": 1.0,
    })
    .to_string();
    let agent = wide("Freefall");
    // SAFETY: `agent` outlives the call; WinHTTP returns a raw handle.
    let session = WinHttpHandle(unsafe {
        WinHttpOpen(
            PCWSTR(agent.as_ptr()),
            WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY,
            PCWSTR::null(),
            PCWSTR::null(),
            0,
        )
    });
    if session.0.is_null() {
        return Err("WinHTTP session".into());
    }
    // SAFETY: `session` is open; timeouts are plain integers.
    unsafe { WinHttpSetTimeouts(session.0, 5000, 5000, 5000, HTTP_TIMEOUT_MS) }.map_err(|e| e.to_string())?;
    let host = wide("api.openai.com");
    // SAFETY: `host` outlives the call; port 443 is HTTPS.
    let connect = WinHttpHandle(unsafe { WinHttpConnect(session.0, PCWSTR(host.as_ptr()), 443, 0) });
    if connect.0.is_null() {
        return Err("WinHTTP connect".into());
    }
    let verb = wide("POST");
    let path = wide("/v1/audio/speech");
    // SAFETY: the strings outlive the call; only HTTPS is allowed.
    let request = WinHttpHandle(unsafe {
        WinHttpOpenRequest(
            connect.0,
            PCWSTR(verb.as_ptr()),
            PCWSTR(path.as_ptr()),
            PCWSTR::null(),
            PCWSTR::null(),
            std::ptr::null(),
            WINHTTP_FLAG_SECURE,
        )
    });
    if request.0.is_null() {
        return Err("WinHTTP request".into());
    }
    // The key goes only in this request's header, never in a log or error.
    let secret: String = key.chars().filter(|c| !c.is_control()).collect();
    let headers = format!("Content-Type: application/json\r\nAccept: audio/pcm\r\nAuthorization: Bearer {secret}\r\n");
    let headers_w: Vec<u16> = headers.encode_utf16().collect();
    let body_bytes = body.as_bytes();
    // SAFETY: all buffers outlive the call and the body is sent whole.
    unsafe {
        WinHttpSendRequest(
            request.0,
            Some(headers_w.as_slice()),
            Some(body_bytes.as_ptr() as *const c_void),
            body_bytes.len() as u32,
            body_bytes.len() as u32,
            0,
        )
    }
    .map_err(|e| e.to_string())?;
    // SAFETY: the request was sent; no reserved pointer is needed.
    unsafe { WinHttpReceiveResponse(request.0, null_mut()) }.map_err(|e| e.to_string())?;
    let mut status: u32 = 0;
    let mut size = size_of::<u32>() as u32;
    // SAFETY: a plain query for the numeric status code.
    unsafe {
        WinHttpQueryHeaders(
            request.0,
            WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
            PCWSTR::null(),
            Some(&mut status as *mut u32 as *mut c_void),
            &mut size,
            null_mut(),
        )
    }
    .map_err(|e| e.to_string())?;
    if status != 200 {
        return Err(format!("HTTP {status}"));
    }
    let mut pending: Vec<u8> = Vec::new();
    loop {
        if cancel.load(Ordering::SeqCst) {
            return Ok(());
        }
        let mut available: u32 = 0;
        // SAFETY: a plain query on the open request.
        unsafe { WinHttpQueryDataAvailable(request.0, &mut available) }.map_err(|e| e.to_string())?;
        if available == 0 {
            break;
        }
        let mut buf = vec![0u8; available as usize];
        let mut read: u32 = 0;
        // SAFETY: `buf` holds `available` bytes; WinHTTP writes at most that.
        unsafe { WinHttpReadData(request.0, buf.as_mut_ptr() as *mut c_void, available, &mut read) }
            .map_err(|e| e.to_string())?;
        if read == 0 {
            break;
        }
        pending.extend_from_slice(&buf[..read as usize]);
        while pending.len() >= CHUNK_BYTES {
            if cancel.load(Ordering::SeqCst) {
                return Ok(());
            }
            let piece: Vec<u8> = pending.drain(..CHUNK_BYTES).collect();
            if tx.send(CloudMsg::Chunk { generation, pcm: piece }).is_err() {
                return Ok(());
            }
        }
    }
    // Whole samples only: an odd trailing byte is not a PCM16 sample.
    let even = pending.len() - pending.len() % 2;
    if even > 0 && !cancel.load(Ordering::SeqCst) {
        let piece: Vec<u8> = pending[..even].to_vec();
        let _ = tx.send(CloudMsg::Chunk { generation, pcm: piece });
    }
    Ok(())
}

// ------------------------------------------------------------------ waveOut player

struct OutBuffer {
    /// Keeps the samples alive while the header points into them.
    _data: Box<[u8]>,
    header: Box<WAVEHDR>,
}

pub(super) struct Player {
    handle: HWAVEOUT,
    buffers: VecDeque<Box<OutBuffer>>,
}

impl Player {
    pub(super) fn open() -> Result<Player, String> {
        let format = WAVEFORMATEX {
            wFormatTag: WAVE_FORMAT_PCM as u16,
            nChannels: 1,
            nSamplesPerSec: SAMPLE_RATE,
            nAvgBytesPerSec: SAMPLE_RATE * 2,
            nBlockAlign: 2,
            wBitsPerSample: 16,
            cbSize: 0,
        };
        let mut handle = HWAVEOUT(null_mut());
        // SAFETY: `format` outlives the call; CALLBACK_NULL means polling.
        let r = unsafe { waveOutOpen(Some(&mut handle), WAVE_MAPPER, &format, None, None, CALLBACK_NULL) };
        if r != MMSYSERR_NOERROR {
            return Err("waveOutOpen".into());
        }
        Ok(Player {
            handle,
            buffers: VecDeque::new(),
        })
    }

    /// Queue one PCM16 chunk for playback; false when nothing was queued.
    pub(super) fn push(&mut self, pcm: &[u8]) -> bool {
        let even = pcm.len() - pcm.len() % 2;
        if even == 0 {
            return false;
        }
        let mut data = pcm[..even].to_vec().into_boxed_slice();
        let mut header = Box::new(WAVEHDR {
            lpData: PSTR(data.as_mut_ptr()),
            dwBufferLength: even as u32,
            ..Default::default()
        });
        // SAFETY: the header and its samples stay boxed until done.
        unsafe {
            if waveOutPrepareHeader(self.handle, header.as_mut(), size_of::<WAVEHDR>() as u32) != MMSYSERR_NOERROR {
                return false;
            }
            if waveOutWrite(self.handle, header.as_mut(), size_of::<WAVEHDR>() as u32) != MMSYSERR_NOERROR {
                let _ = waveOutUnprepareHeader(self.handle, header.as_mut(), size_of::<WAVEHDR>() as u32);
                return false;
            }
        }
        self.buffers.push_back(Box::new(OutBuffer { _data: data, header }));
        true
    }

    fn clean(&mut self) {
        while let Some(front) = self.buffers.front() {
            if front.header.dwFlags & WHDR_DONE == 0 {
                break;
            }
            let Some(mut buf) = self.buffers.pop_front() else {
                break;
            };
            // SAFETY: the buffer was prepared on this handle and is done.
            unsafe {
                let _ = waveOutUnprepareHeader(self.handle, buf.header.as_mut(), size_of::<WAVEHDR>() as u32);
            }
        }
    }

    /// True while queued audio is still playing.
    fn playing(&mut self) -> bool {
        self.clean();
        !self.buffers.is_empty()
    }
}

impl Drop for Player {
    fn drop(&mut self) {
        // SAFETY: the handle is open; reset returns every buffer first.
        unsafe {
            let _ = waveOutReset(self.handle);
        }
        for mut buf in self.buffers.drain(..) {
            // SAFETY: prepared on this handle above.
            unsafe {
                let _ = waveOutUnprepareHeader(self.handle, buf.header.as_mut(), size_of::<WAVEHDR>() as u32);
            }
        }
        // SAFETY: every buffer is unprepared before the device is closed.
        unsafe {
            let _ = waveOutClose(self.handle);
        }
    }
}
