//! The clipboard on Windows: `copy X Y W H` puts the brain's PNG on it as the
//! registered "PNG" format (what browsers, chat and image apps paste), and the
//! answer card's Copy puts plain text on it (CF_UNICODETEXT). The picture is
//! validated by the session (`clients/core/src/clipboard.rs`).

use std::time::Duration;

use freefall_client_core::backend::Clipboard;
use windows::Win32::Foundation::{HANDLE, HGLOBAL};
use windows::Win32::System::DataExchange::{
    CloseClipboard, EmptyClipboard, GetClipboardData, OpenClipboard, RegisterClipboardFormatW, SetClipboardData,
};
use windows::Win32::System::Memory::{GMEM_MOVEABLE, GlobalAlloc, GlobalLock, GlobalSize, GlobalUnlock};
use windows::core::w;

/// CF_UNICODETEXT (winuser.h / winbase.h).
const CF_UNICODETEXT: u32 = 13;

pub struct WinClipboard;

/// Put `bytes` on the clipboard in `format`, replacing what was there.
/// Another app may hold the clipboard for a moment: it is retried a few times.
fn put(format: u32, bytes: &[u8]) -> Result<(), String> {
    if bytes.is_empty() {
        return Err("clipboard: nothing to copy".into());
    }
    let mut opened = false;
    for _ in 0..10 {
        // SAFETY: OpenClipboard on no window; CloseClipboard is paired below.
        if unsafe { OpenClipboard(None) }.is_ok() {
            opened = true;
            break;
        }
        std::thread::sleep(Duration::from_millis(20));
    }
    if !opened {
        return Err("clipboard: could not open the clipboard".into());
    }
    // SAFETY: the memory handle is either freed here or owned by the
    // clipboard; the clipboard is closed on every path.
    unsafe {
        let r = (|| -> Result<(), String> {
            EmptyClipboard().map_err(|e| format!("clipboard: empty: {e}"))?;
            let h = GlobalAlloc(GMEM_MOVEABLE, bytes.len()).map_err(|e| format!("clipboard: alloc: {e}"))?;
            let p = GlobalLock(h);
            if p.is_null() {
                return Err("clipboard: lock".into());
            }
            std::ptr::copy_nonoverlapping(bytes.as_ptr(), p as *mut u8, bytes.len());
            let _ = GlobalUnlock(h);
            // Once set, the clipboard owns the memory handle.
            SetClipboardData(format, Some(HANDLE(h.0))).map_err(|e| format!("clipboard: set: {e}"))?;
            Ok(())
        })();
        let _ = CloseClipboard();
        r
    }
}

fn png_format() -> Result<u32, String> {
    // SAFETY: a constant format name.
    let format = unsafe { RegisterClipboardFormatW(w!("PNG")) };
    if format == 0 {
        return Err("clipboard: no PNG format".into());
    }
    Ok(format)
}

fn write_png(png: &[u8]) -> Result<(), String> {
    if png.is_empty() {
        return Err("clipboard: no picture".into());
    }
    put(png_format()?, png)
}

/// Bytes of the clipboard's `format`, or None when it holds no such format.
fn get(format: u32) -> Result<Option<Vec<u8>>, String> {
    let mut opened = false;
    for _ in 0..10 {
        // SAFETY: OpenClipboard on no window; CloseClipboard is paired below.
        if unsafe { OpenClipboard(None) }.is_ok() {
            opened = true;
            break;
        }
        std::thread::sleep(Duration::from_millis(20));
    }
    if !opened {
        return Err("clipboard: could not open the clipboard".into());
    }
    // SAFETY: the clipboard is closed on every path; the returned copy is
    // made before the handle is released.
    unsafe {
        let r = (|| -> Result<Option<Vec<u8>>, String> {
            let h = match GetClipboardData(format) {
                Ok(h) if !h.0.is_null() => h,
                _ => return Ok(None),
            };
            let hg = HGLOBAL(h.0);
            let size = GlobalSize(hg);
            if size == 0 {
                return Ok(None);
            }
            let p = GlobalLock(hg);
            if p.is_null() {
                return Ok(None);
            }
            let bytes = std::slice::from_raw_parts(p as *const u8, size).to_vec();
            let _ = GlobalUnlock(hg);
            Ok(Some(bytes))
        })();
        let _ = CloseClipboard();
        r
    }
}

fn read_text() -> Result<Option<String>, String> {
    let Some(bytes) = get(CF_UNICODETEXT)? else {
        return Ok(None);
    };
    if bytes.len() < 2 {
        return Ok(None);
    }
    let wide: Vec<u16> = bytes
        .chunks_exact(2)
        .map(|c| u16::from_le_bytes([c[0], c[1]]))
        .take_while(|u| *u != 0)
        .collect();
    if wide.is_empty() {
        return Ok(None);
    }
    Ok(Some(String::from_utf16_lossy(&wide)))
}

fn read_png() -> Result<Option<Vec<u8>>, String> {
    let format = match png_format() {
        Ok(f) => f,
        Err(_) => return Ok(None),
    };
    let Some(bytes) = get(format)? else {
        return Ok(None);
    };
    Ok((!bytes.is_empty()).then_some(bytes))
}

fn write_text(text: &str) -> Result<(), String> {
    if text.is_empty() {
        return Err("clipboard: no text".into());
    }
    // UTF-16, null-terminated (CF_UNICODETEXT).
    let wide: Vec<u16> = text.encode_utf16().chain(std::iter::once(0)).collect();
    // SAFETY: `wide` outlives the byte view, which `put` copies before
    // returning.
    let bytes = unsafe { std::slice::from_raw_parts(wide.as_ptr() as *const u8, wide.len() * 2) };
    put(CF_UNICODETEXT, bytes)
}

/// Copy plain text from a tray dialog (the History window's Copy log): a
/// failure is reported to the caller, never fatal.
pub(crate) fn copy_text(text: &str) -> Result<(), String> {
    write_text(text)
}

impl Clipboard for WinClipboard {
    fn write_png(&mut self, png: &[u8]) -> Result<(), String> {
        write_png(png)
    }
    fn write_text(&mut self, text: &str) -> Result<(), String> {
        write_text(text)
    }
    fn read_text(&mut self) -> Result<Option<String>, String> {
        read_text()
    }
    fn read_png(&mut self) -> Result<Option<Vec<u8>>, String> {
        read_png()
    }
}
