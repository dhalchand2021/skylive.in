//! The microphone: WASAPI shared mode on the default capture device, asked
//! for 24 kHz mono PCM16 directly (AUTOCONVERTPCM with the default-quality
//! resampler), so no resampling happens here. Polled; open only while the
//! talk keys are held. The decisions (chunking, error wording) are in
//! [`crate::tray`].

use windows::Win32::Media::Audio::{
    AUDCLNT_BUFFERFLAGS_SILENT, AUDCLNT_SHAREMODE_SHARED, AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM,
    AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY, IAudioCaptureClient, IAudioClient, IMMDeviceEnumerator,
    MMDeviceEnumerator, WAVE_FORMAT_PCM, WAVEFORMATEX, eCapture, eConsole,
};
use windows::Win32::System::Com::{CLSCTX_ALL, CoCreateInstance};

use crate::tray::{MIC_RATE, mic_error};

pub struct Mic {
    client: IAudioClient,
    capture: IAudioCaptureClient,
}

impl Mic {
    /// Open the default microphone and start capturing. COM must be
    /// initialized on this thread (`win::init`).
    pub fn open() -> Result<Mic, String> {
        let fail = |e: windows::core::Error| mic_error(e.code().0, &e.message());
        // SAFETY: COM calls on this thread's apartment; the format struct
        // outlives Initialize, which copies it.
        unsafe {
            let devices: IMMDeviceEnumerator = CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL).map_err(fail)?;
            let device = devices.GetDefaultAudioEndpoint(eCapture, eConsole).map_err(fail)?;
            let client: IAudioClient = device.Activate(CLSCTX_ALL, None).map_err(fail)?;
            let format = WAVEFORMATEX {
                wFormatTag: WAVE_FORMAT_PCM as u16,
                nChannels: 1,
                nSamplesPerSec: MIC_RATE,
                nAvgBytesPerSec: MIC_RATE * 2,
                nBlockAlign: 2,
                wBitsPerSample: 16,
                cbSize: 0,
            };
            // 200 ms of buffer, in 100 ns units; read every 10 ms or so.
            client
                .Initialize(
                    AUDCLNT_SHAREMODE_SHARED,
                    AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM | AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY,
                    2_000_000,
                    0,
                    &format,
                    None,
                )
                .map_err(fail)?;
            let capture: IAudioCaptureClient = client.GetService().map_err(fail)?;
            client.Start().map_err(fail)?;
            Ok(Mic { client, capture })
        }
    }

    /// Every sample captured since the last read, PCM16 little endian
    /// (possibly empty). Silent packets come back as zeros.
    pub fn read(&mut self) -> Result<Vec<u8>, String> {
        let fail = |e: windows::core::Error| mic_error(e.code().0, &e.message());
        let mut out = Vec::new();
        // SAFETY: each GetBuffer is paired with ReleaseBuffer, and the buffer
        // (frames x 2 bytes for this mono PCM16 format) is copied in between.
        unsafe {
            loop {
                let packet = self.capture.GetNextPacketSize().map_err(fail)?;
                if packet == 0 {
                    return Ok(out);
                }
                let mut data = std::ptr::null_mut();
                let mut frames = 0u32;
                let mut flags = 0u32;
                self.capture
                    .GetBuffer(&mut data, &mut frames, &mut flags, None, None)
                    .map_err(fail)?;
                let bytes = frames as usize * 2;
                if flags & (AUDCLNT_BUFFERFLAGS_SILENT.0 as u32) != 0 || data.is_null() {
                    out.resize(out.len() + bytes, 0);
                } else {
                    out.extend_from_slice(std::slice::from_raw_parts(data, bytes));
                }
                self.capture.ReleaseBuffer(frames).map_err(fail)?;
            }
        }
    }
}

impl Drop for Mic {
    fn drop(&mut self) {
        // SAFETY: stops the stream this struct started.
        unsafe {
            let _ = self.client.Stop();
        }
    }
}
