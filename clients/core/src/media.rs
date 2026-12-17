//! Binary media frames: `[1 byte kind][8 bytes float64 ts][4 bytes uint32 seq][payload]`,
//! header big endian (struct `>BdI`, 13 bytes).

pub const HEADER_BYTES: usize = 13;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum MediaKind {
    /// Client -> brain JPEG screen frame (legacy, metadata as a separate event).
    ScreenFrame = 1,
    /// Client -> brain PCM16 24 kHz mono audio.
    AudioIn = 2,
    /// Brain -> client PCM16 24 kHz mono agent voice.
    VoiceOut = 3,
    /// Client -> brain: JPEG screen frame with its FrameMeta in the same
    /// message: `[4 bytes uint32 BE meta length][meta JSON UTF-8][JPEG]`.
    ScreenFrameWithMeta = 4,
}

impl MediaKind {
    pub fn from_byte(b: u8) -> Option<MediaKind> {
        match b {
            1 => Some(MediaKind::ScreenFrame),
            2 => Some(MediaKind::AudioIn),
            3 => Some(MediaKind::VoiceOut),
            4 => Some(MediaKind::ScreenFrameWithMeta),
            _ => None,
        }
    }
}

pub fn encode(kind: MediaKind, ts: f64, seq: u32, payload: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(HEADER_BYTES + payload.len());
    out.push(kind as u8);
    out.extend_from_slice(&ts.to_be_bytes());
    out.extend_from_slice(&seq.to_be_bytes());
    out.extend_from_slice(payload);
    out
}

/// A screen frame whose metadata JSON travels inside the same binary message.
pub fn encode_screen_frame(ts: f64, seq: u32, meta_json: &[u8], jpeg: &[u8]) -> Vec<u8> {
    let mut payload = Vec::with_capacity(4 + meta_json.len() + jpeg.len());
    payload.extend_from_slice(&(meta_json.len() as u32).to_be_bytes());
    payload.extend_from_slice(meta_json);
    payload.extend_from_slice(jpeg);
    encode(MediaKind::ScreenFrameWithMeta, ts, seq, &payload)
}

/// Splits a kind-4 payload into (meta JSON, JPEG).
pub fn split_screen_meta(payload: &[u8]) -> Result<(&[u8], &[u8]), String> {
    if payload.len() < 4 {
        return Err("short bundled frame".into());
    }
    let n = u32::from_be_bytes(payload[..4].try_into().unwrap()) as usize;
    if n > payload.len() - 4 {
        return Err("bundled frame metadata length out of range".into());
    }
    Ok((&payload[4..4 + n], &payload[4 + n..]))
}

pub fn decode(frame: &[u8]) -> Result<(MediaKind, f64, u32, &[u8]), String> {
    if frame.len() < HEADER_BYTES {
        return Err("short media frame".into());
    }
    let kind = MediaKind::from_byte(frame[0]).ok_or("unknown media kind")?;
    let ts = f64::from_be_bytes(frame[1..9].try_into().unwrap());
    let seq = u32::from_be_bytes(frame[9..13].try_into().unwrap());
    if !ts.is_finite() || ts < 0.0 {
        return Err("invalid media timestamp".into());
    }
    Ok((kind, ts, seq, &frame[HEADER_BYTES..]))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn round_trip_matches_python_struct_layout() {
        let f = encode(MediaKind::ScreenFrame, 0.5, 17, b"jpeg");
        // struct.pack(">BdI", 1, 0.5, 17) in Python
        assert_eq!(&f[..13], &[1, 0x3f, 0xe0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 17]);
        let (k, ts, seq, p) = decode(&f).unwrap();
        assert_eq!((k, ts, seq, p), (MediaKind::ScreenFrame, 0.5, 17, &b"jpeg"[..]));
        assert!(decode(&f[..5]).is_err());
        assert!(decode(&encode(MediaKind::VoiceOut, f64::NAN, 1, b"")).is_err());
    }

    #[test]
    fn bundled_screen_frame_round_trips_meta_and_jpeg() {
        let f = encode_screen_frame(0.5, 17, br#"{"seq":17}"#, b"\xff\xd8jpeg");
        let (kind, ts, seq, payload) = decode(&f).unwrap();
        assert_eq!((kind, ts, seq), (MediaKind::ScreenFrameWithMeta, 0.5, 17));
        let (meta, jpeg) = split_screen_meta(payload).unwrap();
        assert_eq!(meta, br#"{"seq":17}"#);
        assert_eq!(jpeg, b"\xff\xd8jpeg");
        assert!(split_screen_meta(&[0, 0, 0, 9, b'{']).is_err());
        assert!(split_screen_meta(&[0, 0]).is_err());
    }
}
