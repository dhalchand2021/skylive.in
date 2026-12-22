//! The clipboard picture of `copy X Y W H`: the base64 PNG the brain cut from
//! the frame, decoded and checked before the client puts it on the clipboard.
//! Pure: the OS clipboard is behind `backend::Clipboard`.

use crate::backend::Clipboard;
use crate::protocol::CommandImage;

/// The user's clipboard before Freefall's `copy` or Insert touched it.
#[derive(Debug, Clone, PartialEq)]
pub enum SavedClipboard {
    Text(String),
    Png(Vec<u8>),
}

/// Save the clipboard when it holds text or an image; None when it is empty
/// or unreadable (then nothing is restored over whatever the user copies next).
pub fn save(clip: &mut dyn Clipboard) -> Option<SavedClipboard> {
    if let Ok(Some(text)) = clip.read_text()
        && !text.is_empty()
    {
        return Some(SavedClipboard::Text(text));
    }
    if let Ok(Some(png)) = clip.read_png()
        && !png.is_empty()
    {
        return Some(SavedClipboard::Png(png));
    }
    None
}

/// Restore a saved clipboard.
pub fn restore(clip: &mut dyn Clipboard, saved: SavedClipboard) -> Result<(), String> {
    match saved {
        SavedClipboard::Text(text) => clip.write_text(&text),
        SavedClipboard::Png(png) => clip.write_png(&png),
    }
}

/// Largest picture accepted for the clipboard: a full 1280 px frame as PNG is
/// well under this.
pub const MAX_CLIPBOARD_PNG: usize = 12 * 1024 * 1024;

const PNG: [u8; 4] = [0x89, 0x50, 0x4E, 0x47];

/// The picture `image` carries, or why it cannot go on the clipboard. A
/// missing, empty, oversized, malformed or non-PNG picture is refused.
pub fn clipboard_png(image: Option<&CommandImage>) -> Result<Vec<u8>, String> {
    let missing = || "copy came without a picture".to_string();
    let img = image.ok_or_else(missing)?;
    if img.png.is_empty() || img.png.len() > MAX_CLIPBOARD_PNG.div_ceil(3) * 4 {
        return Err(missing());
    }
    let png = decode(&img.png).ok_or_else(missing)?;
    if png.is_empty() || png.len() > MAX_CLIPBOARD_PNG || !png.starts_with(&PNG) {
        return Err(missing());
    }
    Ok(png)
}

/// Standard base64 (A-Z, a-z, 0-9, +, / and = padding) to bytes. None for
/// anything malformed: a bad character, a length not a multiple of four, or
/// padding that is not at the end.
fn decode(text: &str) -> Option<Vec<u8>> {
    let bytes = text.as_bytes();
    if bytes.is_empty() || bytes.len() % 4 != 0 {
        return None;
    }
    let val = |b: u8| -> Option<u32> {
        Some(match b {
            b'A'..=b'Z' => (b - b'A') as u32,
            b'a'..=b'z' => (b - b'a' + 26) as u32,
            b'0'..=b'9' => (b - b'0' + 52) as u32,
            b'+' => 62,
            b'/' => 63,
            _ => return None,
        })
    };
    let chunks = bytes.len() / 4;
    let mut out = Vec::with_capacity(chunks * 3);
    for (i, chunk) in bytes.chunks_exact(4).enumerate() {
        let pad = chunk.iter().rev().take_while(|&&b| b == b'=').count();
        if pad > 2 || (pad > 0 && i + 1 != chunks) {
            return None;
        }
        let mut n = 0u32;
        for (j, &b) in chunk.iter().enumerate() {
            let v = if j >= 4 - pad { 0 } else { val(b)? };
            n = (n << 6) | v;
        }
        out.push((n >> 16) as u8);
        if pad < 2 {
            out.push((n >> 8) as u8);
        }
        if pad < 1 {
            out.push(n as u8);
        }
    }
    Some(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn img(png: &str) -> CommandImage {
        CommandImage {
            png: png.into(),
            width: None,
            height: None,
        }
    }

    #[test]
    fn decodes_a_png_and_refuses_anything_else() {
        // "iVBORw0KGgo=" is the PNG signature: 89 50 4E 47 0D 0A 1A 0A.
        assert_eq!(
            clipboard_png(Some(&img("iVBORw0KGgo="))).unwrap(),
            [0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A]
        );
        let missing = "copy came without a picture";
        assert_eq!(clipboard_png(None).unwrap_err(), missing);
        assert_eq!(clipboard_png(Some(&img(""))).unwrap_err(), missing);
        // Not a PNG, not base64, cut short, or padding in the middle.
        assert_eq!(clipboard_png(Some(&img("PGh0bWw+"))).unwrap_err(), missing);
        assert_eq!(clipboard_png(Some(&img("iVBORw0KGgo"))).unwrap_err(), missing);
        assert_eq!(clipboard_png(Some(&img("not base64!"))).unwrap_err(), missing);
        assert_eq!(clipboard_png(Some(&img("iVBORw0K!go="))).unwrap_err(), missing);
        assert_eq!(clipboard_png(Some(&img("iVBO=Rw0KGo="))).unwrap_err(), missing);
        assert_eq!(clipboard_png(Some(&img("===="))).unwrap_err(), missing);
        // Over the limit is refused before it is decoded.
        let big = "A".repeat(MAX_CLIPBOARD_PNG.div_ceil(3) * 4 + 4);
        assert_eq!(clipboard_png(Some(&img(&big))).unwrap_err(), missing);
    }
}
