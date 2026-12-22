//! Push-to-talk microphone capture (`AudioInput`) through WinMM waveIn:
//! PCM16 24 kHz mono, the same format the brain transcribes. The
//! microphone opens only while the user holds the talk key (Settings >
//! Voice); polling collects finished buffers and arms them again, and
//! stopping returns the last captured chunks.
//!
//! The Windows microphone privacy setting is checked before opening
//! (`ConsentStore\microphone`): a blocked desktop app is refused with a
//! reason the user can act on (Settings > Privacy & security >
//! Microphone). Listing devices never opens the microphone.

use std::mem::size_of;
use std::ptr::null_mut;

use freefall_client_core::backend::{AudioInput, AudioOutput};
use freefall_client_core::voice::AudioStartError;
use windows::Win32::Foundation::{ERROR_NO_MORE_ITEMS, ERROR_SUCCESS};
use windows::Win32::Media::Audio::{
    CALLBACK_NULL, HWAVEIN, WAVEFORMATEX, WAVEHDR, WAVEINCAPSW, WAVE_FORMAT_PCM, WAVE_MAPPER,
    WHDR_DONE, waveInAddBuffer, waveInClose, waveInGetDevCapsW, waveInGetNumDevs, waveInOpen, waveInPrepareHeader,
    waveInReset, waveInStart, waveInStop, waveInUnprepareHeader,
};
use windows::Win32::System::Registry::{
    HKEY, HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE, KEY_READ, RRF_RT_REG_SZ, RegCloseKey, RegEnumKeyExW, RegGetValueW,
    RegOpenKeyExW,
};
use windows::Win32::UI::Input::KeyboardAndMouse::GetAsyncKeyState;
use windows::Win32::UI::Shell::ShellExecuteW;
use windows::Win32::UI::WindowsAndMessaging::SW_SHOWNORMAL;
use windows::core::{PCWSTR, PSTR, PWSTR};

use crate::tray::Shortcut;

const SAMPLE_RATE: u32 = 24_000;
const CHANNELS: u16 = 1;
const BITS: u16 = 16;
/// 40 ms at 24 kHz mono 16-bit.
const BUFFER_BYTES: usize = 1920;
const BUFFERS: usize = 4;
/// The WinMM success code (mmsyserr.h).
const MMSYSERR_NOERROR: u32 = 0;

fn wide(text: &str) -> Vec<u16> {
    text.encode_utf16().chain(std::iter::once(0)).collect()
}

/// The input devices Windows lists ("Microphone Array (Realtek)"), never
/// opening one.
pub fn input_devices() -> Vec<String> {
    let n = unsafe { waveInGetNumDevs() };
    let mut out = Vec::new();
    for i in 0..n {
        let mut caps = WAVEINCAPSW::default();
        // SAFETY: `caps` is a valid WAVEINCAPSW for the duration of the call.
        let r = unsafe { waveInGetDevCapsW(i as usize, &mut caps, size_of::<WAVEINCAPSW>() as u32) };
        if r != MMSYSERR_NOERROR {
            continue;
        }
        // WAVEINCAPSW is packed: read the name aligned into a local first.
        let pname: [u16; 32] = unsafe { std::ptr::read_unaligned(std::ptr::addr_of!(caps.szPname)) };
        let len = pname.iter().position(|&c| c == 0).unwrap_or(pname.len());
        out.push(String::from_utf16_lossy(&pname[..len]));
    }
    out
}

/// A string value from the registry (`value`: None = the key's default).
fn registry_string(root: HKEY, path: &str, value: Option<&str>) -> Option<String> {
    let subkey = wide(path);
    let name = value.map(wide);
    let lpvalue = match &name {
        Some(v) => PCWSTR(v.as_ptr()),
        None => PCWSTR::null(),
    };
    let mut size: u32 = 0;
    // SAFETY: the strings are null-terminated and outlive both calls.
    let status = unsafe {
        RegGetValueW(
            root,
            PCWSTR(subkey.as_ptr()),
            lpvalue,
            RRF_RT_REG_SZ,
            None,
            None,
            Some(&mut size),
        )
    };
    if status != ERROR_SUCCESS || size < 2 {
        return None;
    }
    let mut buf = vec![0u16; (size as usize).div_ceil(2)];
    // SAFETY: `buf` holds `size` bytes; RegGetValueW writes at most that.
    let status = unsafe {
        RegGetValueW(
            root,
            PCWSTR(subkey.as_ptr()),
            lpvalue,
            RRF_RT_REG_SZ,
            None,
            Some(buf.as_mut_ptr() as *mut core::ffi::c_void),
            Some(&mut size),
        )
    };
    if status != ERROR_SUCCESS {
        return None;
    }
    let len = (size as usize / 2).min(buf.len());
    let text = String::from_utf16_lossy(&buf[..len]);
    Some(text.trim_end_matches('\0').to_string())
}

/// Whether Windows lets desktop apps use the microphone: Settings >
/// Privacy & security > Microphone > "Let desktop apps access your
/// microphone" (`ConsentStore\microphone\NonPackaged`, per-user). Only an
/// explicit "Deny" blocks it.
pub fn microphone_allowed() -> bool {
    let non_packaged = "Software\\Microsoft\\Windows\\CurrentVersion\\CapabilityAccessManager\\ConsentStore\\microphone\\NonPackaged";
    let packaged = "Software\\Microsoft\\Windows\\CurrentVersion\\CapabilityAccessManager\\ConsentStore\\microphone";
    let value = registry_string(HKEY_CURRENT_USER, non_packaged, Some("Value"))
        .or_else(|| registry_string(HKEY_CURRENT_USER, packaged, Some("Value")));
    !matches!(value.as_deref(), Some("Deny"))
}

/// The SAPI voice tokens this PC lists: (token id, display name). Listing
/// reads the registry only; it never opens a voice.
pub fn local_voices() -> Vec<(String, String)> {
    let mut out: Vec<(String, String)> = Vec::new();
    for (root, root_name) in [(HKEY_LOCAL_MACHINE, "HKEY_LOCAL_MACHINE"), (HKEY_CURRENT_USER, "HKEY_CURRENT_USER")] {
        let path = "SOFTWARE\\Microsoft\\Speech\\Voices\\Tokens";
        let subkey = wide(path);
        let mut key = HKEY(null_mut());
        // SAFETY: a plain registry open; `key` is closed below.
        let status = unsafe { RegOpenKeyExW(root, PCWSTR(subkey.as_ptr()), None, KEY_READ, &mut key) };
        if status != ERROR_SUCCESS {
            continue;
        }
        let mut index: u32 = 0;
        loop {
            let mut name = [0u16; 256];
            let mut len = name.len() as u32;
            // SAFETY: the buffer holds `len` UTF-16 code units.
            let status = unsafe {
                RegEnumKeyExW(
                    key,
                    index,
                    Some(PWSTR(name.as_mut_ptr())),
                    &mut len,
                    None,
                    None,
                    None,
                    None,
                )
            };
            if status == ERROR_NO_MORE_ITEMS {
                break;
            }
            index += 1;
            if status != ERROR_SUCCESS {
                continue;
            }
            let token = String::from_utf16_lossy(&name[..len as usize]);
            let full = format!("{path}\\{token}");
            let id = format!("{root_name}\\{full}");
            let display = registry_string(root, &full, None).filter(|n| !n.trim().is_empty());
            let label = display.unwrap_or_else(|| token.clone());
            if !out.iter().any(|(_, n)| n == &label) {
                out.push((id, label));
            }
        }
        // SAFETY: `key` came from RegOpenKeyExW above.
        unsafe {
            let _ = RegCloseKey(key);
        }
    }
    out
}

/// Open the pointer lock / privacy page of the Windows Settings app so the
/// user can allow the microphone.
pub fn open_microphone_settings() {
    let verb = wide("open");
    let uri = wide("ms-settings:privacy-microphone");
    // SAFETY: both strings are null-terminated and outlive the call.
    unsafe {
        let _ = ShellExecuteW(
            None,
            PCWSTR(verb.as_ptr()),
            PCWSTR(uri.as_ptr()),
            PCWSTR::null(),
            PCWSTR::null(),
            SW_SHOWNORMAL,
        );
    }
}

/// True while the talk keys of `key` are held down (`GetAsyncKeyState`'s
/// high bit).
pub fn talk_held(key: Shortcut) -> bool {
    key.held(|vk| {
        // SAFETY: GetAsyncKeyState only reads key state.
        unsafe { GetAsyncKeyState(vk as i32) < 0 }
    })
}

struct Buffer {
    data: Box<[u8]>,
    header: Box<WAVEHDR>,
}

/// WinMM waveIn capture: four 40 ms buffers armed while the microphone is
/// open. `poll` copies each finished buffer and arms it again; `stop`
/// resets the device and returns what was captured last.
#[derive(Default)]
pub struct WinAudioInput {
    handle: Option<HWAVEIN>,
    buffers: Vec<Buffer>,
}

fn arm(handle: HWAVEIN, buf: &mut Buffer) -> u32 {
    // SAFETY: the header and its data stay boxed where they were prepared.
    unsafe {
        buf.header.dwFlags = 0;
        buf.header.dwBytesRecorded = 0;
        buf.header.dwBufferLength = buf.data.len() as u32;
        buf.header.lpData = PSTR(buf.data.as_mut_ptr());
        let r = waveInPrepareHeader(handle, buf.header.as_mut(), size_of::<WAVEHDR>() as u32);
        if r != MMSYSERR_NOERROR {
            return r;
        }
        waveInAddBuffer(handle, buf.header.as_mut(), size_of::<WAVEHDR>() as u32)
    }
}

impl WinAudioInput {
    fn close(&mut self) -> Vec<Vec<u8>> {
        let Some(handle) = self.handle.take() else {
            return Vec::new();
        };
        let mut out = Vec::new();
        // SAFETY: `handle` is open and only used on this thread.
        unsafe {
            let _ = waveInStop(handle);
            let _ = waveInReset(handle);
        }
        for buf in self.buffers.iter_mut() {
            if buf.header.dwFlags & WHDR_DONE != 0 {
                let n = (buf.header.dwBytesRecorded as usize).min(buf.data.len());
                if n > 0 {
                    out.push(buf.data[..n].to_vec());
                }
            }
            // SAFETY: the buffer was prepared on this handle.
            unsafe {
                let _ = waveInUnprepareHeader(handle, buf.header.as_mut(), size_of::<WAVEHDR>() as u32);
            }
        }
        self.buffers.clear();
        // SAFETY: every buffer is unprepared before the device is closed.
        unsafe {
            let _ = waveInClose(handle);
        }
        out
    }
}

impl AudioInput for WinAudioInput {
    fn available(&self) -> bool {
        true
    }

    fn devices(&self) -> Vec<String> {
        input_devices()
    }

    fn start(&mut self, device: Option<&str>) -> Result<(), AudioStartError> {
        if self.handle.is_some() {
            let _ = self.close();
        }
        if !microphone_allowed() {
            return Err(AudioStartError::Permission);
        }
        let count = unsafe { waveInGetNumDevs() };
        if count == 0 {
            return Err(AudioStartError::NoMicrophone);
        }
        // The saved device when it is connected; a device that vanished
        // falls back to the system default.
        let id = match device.filter(|d| !d.trim().is_empty()) {
            Some(name) => input_devices()
                .iter()
                .position(|n| n.eq_ignore_ascii_case(name.trim()))
                .map(|i| i as u32)
                .unwrap_or(WAVE_MAPPER),
            None => WAVE_MAPPER,
        };
        let format = WAVEFORMATEX {
            wFormatTag: WAVE_FORMAT_PCM as u16,
            nChannels: CHANNELS,
            nSamplesPerSec: SAMPLE_RATE,
            nAvgBytesPerSec: SAMPLE_RATE * CHANNELS as u32 * (BITS as u32 / 8),
            nBlockAlign: CHANNELS * (BITS / 8),
            wBitsPerSample: BITS,
            cbSize: 0,
        };
        let mut handle = HWAVEIN(null_mut());
        // SAFETY: `format` outlives waveInOpen; CALLBACK_NULL means polling.
        let r = unsafe { waveInOpen(Some(&mut handle), id, &format, None, None, CALLBACK_NULL) };
        if r != MMSYSERR_NOERROR {
            return Err(AudioStartError::Unavailable);
        }
        let mut buffers: Vec<Buffer> = Vec::with_capacity(BUFFERS);
        for _ in 0..BUFFERS {
            let data = vec![0u8; BUFFER_BYTES].into_boxed_slice();
            let mut buf = Buffer {
                data,
                header: Box::new(WAVEHDR {
                    lpData: PSTR(null_mut()),
                    dwBufferLength: BUFFER_BYTES as u32,
                    ..Default::default()
                }),
            };
            if arm(handle, &mut buf) != MMSYSERR_NOERROR {
                for b in buffers.iter_mut() {
                    // SAFETY: prepared on this handle above.
                    unsafe {
                        let _ = waveInUnprepareHeader(handle, b.header.as_mut(), size_of::<WAVEHDR>() as u32);
                    }
                }
                // SAFETY: `handle` was opened above and is not in use.
                unsafe {
                    let _ = waveInClose(handle);
                }
                return Err(AudioStartError::Unavailable);
            }
            buffers.push(buf);
        }
        // SAFETY: the device is open and every buffer is armed.
        let r = unsafe { waveInStart(handle) };
        if r != MMSYSERR_NOERROR {
            for b in buffers.iter_mut() {
                // SAFETY: prepared on this handle above.
                unsafe {
                    let _ = waveInUnprepareHeader(handle, b.header.as_mut(), size_of::<WAVEHDR>() as u32);
                }
            }
            // SAFETY: as above.
            unsafe {
                let _ = waveInClose(handle);
            }
            return Err(AudioStartError::Unavailable);
        }
        self.handle = Some(handle);
        self.buffers = buffers;
        Ok(())
    }

    fn poll(&mut self) -> Result<Vec<Vec<u8>>, AudioStartError> {
        let Some(handle) = self.handle else {
            return Ok(Vec::new());
        };
        let mut out = Vec::new();
        for buf in self.buffers.iter_mut() {
            if buf.header.dwFlags & WHDR_DONE == 0 {
                continue;
            }
            let n = (buf.header.dwBytesRecorded as usize).min(buf.data.len());
            if n > 0 {
                out.push(buf.data[..n].to_vec());
            }
            // SAFETY: `handle` is open and `buf` was prepared on it.
            unsafe {
                let _ = waveInUnprepareHeader(handle, buf.header.as_mut(), size_of::<WAVEHDR>() as u32);
            }
            if arm(handle, buf) != MMSYSERR_NOERROR {
                return Err(AudioStartError::Unavailable);
            }
        }
        Ok(out)
    }

    fn stop(&mut self) -> Vec<Vec<u8>> {
        self.close()
    }

    fn running(&self) -> bool {
        self.handle.is_some()
    }
}

impl Drop for WinAudioInput {
    fn drop(&mut self) {
        let _ = self.close();
    }
}

/// The live model's voice: PCM16 24 kHz mono chunks (media kind 3) played
/// through WinMM waveOut as they stream in. `stop` drops queued voice
/// (barge-in, Live off, Esc twice, a stop).
#[derive(Default)]
pub struct WinAudioOutput {
    player: Option<super::speech::Player>,
}

impl AudioOutput for WinAudioOutput {
    fn available(&self) -> bool {
        true
    }

    fn write(&mut self, pcm: &[u8]) -> Result<(), String> {
        if self.player.is_none() {
            self.player = Some(super::speech::Player::open()?);
        }
        let Some(player) = self.player.as_mut() else {
            return Err("waveOutOpen".into());
        };
        if player.push(pcm) {
            Ok(())
        } else {
            self.player = None;
            Err("waveOutWrite".into())
        }
    }

    fn stop(&mut self) {
        if let Some(player) = self.player.take() {
            drop(player); // waveOutReset drops whatever is still queued
        }
    }
}
