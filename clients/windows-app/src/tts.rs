//! Spoken replies: `say` lines are read aloud with the built-in Windows
//! voice (SAPI `SpVoice`), the counterpart of the Mac app's on-device
//! `AVSpeechSynthesizer`. No key, no network. `stop` silences speech at once
//! (Stop, Esc twice, a new push to talk).

use std::sync::mpsc::{Sender, channel};
use std::thread;
use std::time::Duration;

use windows::Win32::Media::Speech::{ISpVoice, SPF_ASYNC, SPF_PURGEBEFORESPEAK};
use windows::Win32::System::Com::{CLSCTX_ALL, COINIT_APARTMENTTHREADED, CoCreateInstance, CoInitializeEx};
use windows::core::{GUID, PCWSTR};

/// CLSID_SpVoice from the SAPI type library.
const CLSID_SPVOICE: GUID = GUID::from_u128(0x96749377_3391_11D2_9EE3_00C04F797396);

/// Commands for the voice thread.
enum Cmd {
    Speak(String),
    Stop,
}

pub struct Speaker {
    tx: Sender<Cmd>,
}

impl Speaker {
    /// Start the voice thread and create its `ISpVoice`.
    pub fn new() -> Result<Speaker, String> {
        let (tx, rx) = channel::<Cmd>();
        let (ready_tx, ready_rx) = channel::<Result<(), String>>();
        thread::Builder::new()
            .name("freefall-tts".into())
            .spawn(move || {
                // SAFETY: COM is initialized as STA on this thread for the
                // whole life of the voice object.
                unsafe {
                    let _ = CoInitializeEx(None, COINIT_APARTMENTTHREADED);
                    let voice: ISpVoice = match CoCreateInstance(&CLSID_SPVOICE, None, CLSCTX_ALL) {
                        Ok(v) => v,
                        Err(e) => {
                            let _ = ready_tx.send(Err(format!("SAPI voice: {e}")));
                            return;
                        }
                    };
                    if ready_tx.send(Ok(())).is_err() {
                        return;
                    }
                    while let Ok(cmd) = rx.recv() {
                        match cmd {
                            Cmd::Speak(text) => {
                                let wide: Vec<u16> = text.encode_utf16().chain(std::iter::once(0)).collect();
                                // SAFETY: wide is NUL-terminated; SPF_ASYNC queues the
                                // speech and SPF_PURGEBEFORESPEAK drops older lines.
                                let _ = voice.Speak(
                                    PCWSTR(wide.as_ptr()),
                                    (SPF_ASYNC.0 | SPF_PURGEBEFORESPEAK.0) as u32,
                                    None,
                                );
                            }
                            Cmd::Stop => {
                                // SAFETY: a null string with PURGE silences the voice now.
                                let _ =
                                    voice.Speak(PCWSTR::null(), (SPF_ASYNC.0 | SPF_PURGEBEFORESPEAK.0) as u32, None);
                            }
                        }
                    }
                }
            })
            .map_err(|e| format!("tts thread: {e}"))?;
        match ready_rx.recv_timeout(Duration::from_secs(5)) {
            Ok(Ok(())) => Ok(Speaker { tx }),
            Ok(Err(e)) => Err(e),
            Err(_) => Err("tts thread did not start".into()),
        }
    }

    /// Queue `text` to be read aloud (replaces anything still speaking).
    pub fn speak(&self, text: &str) {
        let clean: String = text
            .replace("```", " ")
            .chars()
            .filter(|c| !c.is_control() || *c == '\n')
            .collect();
        let clean = clean.trim();
        if clean.is_empty() {
            return;
        }
        let _ = self.tx.send(Cmd::Speak(clean.to_string()));
    }

    /// Silence the voice now.
    pub fn stop(&self) {
        let _ = self.tx.send(Cmd::Stop);
    }
}
