//! Speech output for `say` replies on Windows (issue #161): SAPI5's
//! `ISpVoice` through COM. `Speak` runs asynchronously; a new reply purges
//! the current one and `stop` purges anything in flight. When the voice
//! cannot be created the backend stays silent, as with no Linux tool.
//!
//! COM is initialized (MTA) by `win::init` before this is created.

use freefall_client_core::backend::Speech;
use windows::Win32::Media::Speech::{ISpVoice, SPF_ASYNC, SPF_IS_NOT_XML, SPF_PURGEBEFORESPEAK};
use windows::Win32::System::Com::{CLSCTX_INPROC_SERVER, CoCreateInstance};
use windows::core::{GUID, HSTRING, PCWSTR};

/// CLSID_SpVoice (SAPI 5): the windows crate exposes `ISpVoice` but not the
/// coclass id.
const CLSID_SP_VOICE: GUID = GUID::from_u128(0x96749377_3391_11d2_9ee3_00c04f797396);

pub struct WinSpeech {
    voice: Option<ISpVoice>,
}

impl WinSpeech {
    pub fn new() -> Self {
        // SAFETY: COM is initialized (MTA) by win::init on this thread.
        let voice: Option<ISpVoice> = unsafe { CoCreateInstance(&CLSID_SP_VOICE, None, CLSCTX_INPROC_SERVER).ok() };
        WinSpeech { voice }
    }
}

impl Default for WinSpeech {
    fn default() -> Self {
        Self::new()
    }
}

impl Speech for WinSpeech {
    fn speak(&mut self, text: &str) -> Result<(), String> {
        let Some(voice) = &self.voice else {
            return Ok(());
        };
        if text.trim().is_empty() {
            return Ok(());
        }
        let wide = HSTRING::from(text);
        // SPF_IS_NOT_XML keeps markup characters literal; PURGEBEFORESPEAK
        // makes a new reply replace the one still speaking.
        let flags = (SPF_ASYNC.0 | SPF_IS_NOT_XML.0 | SPF_PURGEBEFORESPEAK.0) as u32;
        // SAFETY: `wide` is a valid null-terminated HSTRING for the call and
        // `voice` was created on this thread; SPF_ASYNC returns at once.
        unsafe { voice.Speak(&wide, flags, None) }.map_err(|err| format!("SAPI Speak: {err}"))
    }

    fn stop(&mut self) {
        if let Some(voice) = &self.voice {
            // SAFETY: a null text with SPF_PURGEBEFORESPEAK stops and clears
            // everything the voice has queued; no new text is spoken.
            let _ = unsafe { voice.Speak(PCWSTR::null(), SPF_PURGEBEFORESPEAK.0 as u32, None) };
        }
    }
}
