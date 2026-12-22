//! Local screen OCR (Windows.Media.Ocr) and numbered Set-of-Mark markers.
//!
//! OCR is opt-in (Settings > Screen text) and runs only on this computer: the
//! JPEG frame is decoded with Windows' own imaging, recognised by the OCR
//! engine installed with the user profile's languages, and dropped again.
//! Nothing is sent to a cloud OCR service, and no image or text from here
//! leaves the computer except in the client's normal frame and element table.
//!
//! Each recognised line is returned as screen text with its box in pixels of
//! the captured frame (origin top-left): the frame's width and height, not
//! the engine's internal scaling. The core drops lines over password fields
//! and marks every OCR row `source: "ocr"`, untrusted screen text.
//!
//! Markers: the optional Set-of-Mark copy of the frame gets a numbered badge
//! at each element's box, drawn by the pure core routine into the decoded
//! pixels and encoded again; the user's screen is never touched.

use std::future::IntoFuture;
use std::task::{Context, Poll, RawWaker, RawWakerVTable, Waker};
use std::time::Duration;

use freefall_client_core::backend::{Markers, Ocr};
use freefall_client_core::markers as mark;
use freefall_client_core::privacy::OcrLine;
use windows::Graphics::Imaging::{BitmapAlphaMode, BitmapDecoder, BitmapPixelFormat, SoftwareBitmap};
use windows::Media::Ocr::OcrEngine;
use windows::Storage::Streams::{DataReader, DataWriter, InMemoryRandomAccessStream};

use super::jpeg::Jpeg;
use crate::frame::Bgra;

fn err(what: &str) -> impl Fn(windows::core::Error) -> String + '_ {
    move |e| format!("ocr: {what}: {e}")
}

fn noop_waker() -> Waker {
    unsafe fn clone(_: *const ()) -> RawWaker {
        RawWaker::new(std::ptr::null(), &VTABLE)
    }
    unsafe fn wake(_: *const ()) {}
    unsafe fn wake_by_ref(_: *const ()) {}
    unsafe fn drop(_: *const ()) {}
    static VTABLE: RawWakerVTable = RawWakerVTable::new(clone, wake, wake_by_ref, drop);
    // SAFETY: the vtable's functions are no-ops on a null data pointer.
    unsafe { Waker::from_raw(RawWaker::new(std::ptr::null(), &VTABLE)) }
}

/// Waits for one WinRT async call on this thread (OCR and image decoding
/// run off the UI thread), polling its status without needing an executor.
fn wait<T, F>(op: windows::core::Result<F>, what: &str) -> Result<T, String>
where
    F: IntoFuture<Output = windows::core::Result<T>>,
{
    let fut = op.map_err(|e| format!("ocr: {what}: {e}"))?;
    let mut fut = Box::pin(fut.into_future());
    let waker = noop_waker();
    let mut cx = Context::from_waker(&waker);
    loop {
        match fut.as_mut().poll(&mut cx) {
            Poll::Ready(Ok(v)) => return Ok(v),
            Poll::Ready(Err(e)) => return Err(format!("ocr: {what}: {e}")),
            Poll::Pending => std::thread::sleep(Duration::from_millis(1)),
        }
    }
}

/// Decodes the JPEG frame into a bitmap the OCR engine and the marker
/// painter can use (8-bit BGRA, premultiplied alpha), on this computer only.
fn bitmap(jpeg: &[u8]) -> Result<SoftwareBitmap, String> {
    let stream = InMemoryRandomAccessStream::new().map_err(err("stream"))?;
    let writer = DataWriter::new().map_err(err("writer"))?;
    writer.WriteBytes(jpeg).map_err(err("write"))?;
    let buffer = writer.DetachBuffer().map_err(err("buffer"))?;
    wait(stream.WriteAsync(&buffer), "stream write")?;
    stream.Seek(0).map_err(err("seek"))?;
    let decoder = wait(BitmapDecoder::CreateAsync(&stream), "decoder")?;
    let bitmap = wait(decoder.GetSoftwareBitmapAsync(), "bitmap")?;
    let format = bitmap.BitmapPixelFormat().map_err(err("format"))?;
    let alpha = bitmap.BitmapAlphaMode().map_err(err("alpha"))?;
    if format == BitmapPixelFormat::Bgra8 && alpha == BitmapAlphaMode::Premultiplied {
        return Ok(bitmap);
    }
    SoftwareBitmap::Convert(&bitmap, BitmapPixelFormat::Bgra8).map_err(err("convert"))
}

/// The decoded pixels as packed BGRA bytes, copied out of the bitmap.
fn pixels(bitmap: &SoftwareBitmap) -> Result<Bgra, String> {
    let width = bitmap.PixelWidth().map_err(err("width"))? as u32;
    let height = bitmap.PixelHeight().map_err(err("height"))? as u32;
    let len = width as usize * height as usize * 4;
    let writer = DataWriter::new().map_err(err("writer"))?;
    // A zero-filled buffer of the right size, copied full from the bitmap.
    writer.WriteBytes(&vec![0u8; len]).map_err(err("alloc"))?;
    let buffer = writer.DetachBuffer().map_err(err("buffer"))?;
    bitmap.CopyToBuffer(&buffer).map_err(err("copy"))?;
    let reader = DataReader::FromBuffer(&buffer).map_err(err("reader"))?;
    let mut data = vec![0u8; len];
    reader.ReadBytes(&mut data).map_err(err("read"))?;
    Ok(Bgra { width, height, data })
}

/// The OS's own OCR engine, local only.
pub struct WinOcr {
    engine: Option<OcrEngine>,
}

impl Default for WinOcr {
    fn default() -> Self {
        Self::new()
    }
}

impl WinOcr {
    pub fn new() -> WinOcr {
        // No OCR language installed for the user profile: OCR is unavailable
        // (the client does not advertise `ocr`), never an error at startup.
        let engine = OcrEngine::TryCreateFromUserProfileLanguages().ok();
        WinOcr { engine }
    }

    /// Only for tests: an engine, when one is installed.
    pub fn engine(&self) -> Option<&OcrEngine> {
        self.engine.as_ref()
    }
}

impl Ocr for WinOcr {
    fn available(&self) -> bool {
        self.engine.is_some()
    }

    fn recognize(&mut self, jpeg: &[u8], width: u32, height: u32) -> Result<Vec<OcrLine>, String> {
        let Some(engine) = &self.engine else {
            return Ok(Vec::new());
        };
        let bitmap = bitmap(jpeg)?;
        let bw = bitmap.PixelWidth().map_err(err("width"))? as f64;
        let bh = bitmap.PixelHeight().map_err(err("height"))? as f64;
        if bw <= 0.0 || bh <= 0.0 {
            return Ok(Vec::new());
        }
        let result = wait(engine.RecognizeAsync(&bitmap), "recognize")?;
        let lines = result.Lines().map_err(err("lines"))?;
        let sx = width as f64 / bw;
        let sy = height as f64 / bh;
        let mut out = Vec::new();
        for i in 0..lines.Size().map_err(err("lines"))? {
            let line = lines.GetAt(i).map_err(err("line"))?;
            let text = line.Text().map_err(err("text"))?.to_string();
            if text.trim().is_empty() {
                continue;
            }
            // Words carry the boxes; a line's box is their union.
            let words = line.Words().map_err(err("words"))?;
            let (mut x1, mut y1, mut x2, mut y2) = (f32::MAX, f32::MAX, f32::MIN, f32::MIN);
            for j in 0..words.Size().map_err(err("words"))? {
                let r = words
                    .GetAt(j)
                    .map_err(err("word"))?
                    .BoundingRect()
                    .map_err(err("rect"))?;
                x1 = x1.min(r.X);
                y1 = y1.min(r.Y);
                x2 = x2.max(r.X + r.Width);
                y2 = y2.max(r.Y + r.Height);
            }
            if x2 <= x1 || y2 <= y1 {
                continue;
            }
            // Frame pixels, clipped to the frame the box must lie in.
            let fx = (x1 as f64 * sx).floor() as i64;
            let fy = (y1 as f64 * sy).floor() as i64;
            let fr = (x2 as f64 * sx).ceil() as i64;
            let fb = (y2 as f64 * sy).ceil() as i64;
            let (x, y) = (fx.clamp(0, width as i64), fy.clamp(0, height as i64));
            let (r, b) = (fr.clamp(0, width as i64), fb.clamp(0, height as i64));
            let (w, h) = (r - x, b - y);
            if w <= 0 || h <= 0 {
                continue;
            }
            out.push(OcrLine {
                text,
                rect: [x, y, w, h],
            });
        }
        Ok(out)
    }
}

/// The optional Set-of-Mark painter: decodes the frame copy, draws the core's
/// numbered badges into its pixels and encodes it again. The user's screen is
/// never touched, and no image leaves the computer for this.
pub struct WinMarkers {
    jpeg: Jpeg,
}

impl WinMarkers {
    pub fn new() -> Result<WinMarkers, String> {
        Ok(WinMarkers { jpeg: Jpeg::new()? })
    }
}

impl Markers for WinMarkers {
    fn available(&self) -> bool {
        true
    }

    fn draw(&mut self, jpeg: &[u8], _width: u32, _height: u32, marks: &[(u32, [i64; 4])]) -> Result<Vec<u8>, String> {
        if marks.is_empty() {
            return Ok(jpeg.to_vec());
        }
        let mut img = pixels(&bitmap(jpeg)?)?;
        let stride = img.width as usize * 4;
        mark::draw_bgra(&mut img.data, img.width, img.height, stride, marks);
        self.jpeg.encode(&img)
    }
}

/// The frame-pixel box of an OCR row in global points, through the frame's
/// mapping (region in points, frame in pixels). Used by tests and proofs.
pub fn ocr_global(rect: [i64; 4], region: [f64; 4], frame: [u32; 2]) -> [f64; 4] {
    freefall_client_core::plan::Mapping { region, frame }.rect_to_global(rect)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A synthetic canvas: a white 32-bit DIB with `text` drawn in a large
    /// black font through GDI. Returns the BGRA image.
    fn canvas(width: i32, height: i32, text: &str) -> Bgra {
        use windows::Win32::Foundation::COLORREF;
        use windows::Win32::Foundation::RECT;
        use windows::Win32::Graphics::Gdi::{
            ANTIALIASED_QUALITY, BI_RGB, BITMAPINFO, BITMAPINFOHEADER, CLIP_DEFAULT_PRECIS, CreateCompatibleDC,
            CreateDIBSection, CreateFontW, DEFAULT_CHARSET, DIB_RGB_COLORS, DT_LEFT, DT_NOPREFIX, DT_TOP, DeleteDC,
            DeleteObject, DrawTextW, FF_DONTCARE, HGDIOBJ, OUT_DEFAULT_PRECIS, PatBlt, SelectObject, SetBkMode,
            SetTextColor, TRANSPARENT, WHITENESS,
        };
        use windows::core::w;
        // SAFETY: every GDI object is created here, used on this thread and
        // deleted before returning; the pixels are copied out while selected.
        unsafe {
            let dc = CreateCompatibleDC(None);
            let bmi = BITMAPINFO {
                bmiHeader: BITMAPINFOHEADER {
                    biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
                    biWidth: width,
                    biHeight: -height, // top-down rows, like the captured BGRA
                    biPlanes: 1,
                    biBitCount: 32,
                    biCompression: BI_RGB.0,
                    ..Default::default()
                },
                ..Default::default()
            };
            let mut bits: *mut std::ffi::c_void = std::ptr::null_mut();
            let dib = CreateDIBSection(Some(dc), &bmi, DIB_RGB_COLORS, &mut bits, None, 0).unwrap();
            let old = SelectObject(dc, HGDIOBJ(dib.0));
            // White background, black text.
            let _ = PatBlt(dc, 0, 0, width, height, WHITENESS);
            let font = CreateFontW(
                96,
                0,
                0,
                0,
                700,
                0,
                0,
                0,
                DEFAULT_CHARSET,
                OUT_DEFAULT_PRECIS,
                CLIP_DEFAULT_PRECIS,
                ANTIALIASED_QUALITY,
                FF_DONTCARE.0 as u32,
                w!("Segoe UI"),
            );
            let old_font = SelectObject(dc, HGDIOBJ(font.0));
            let _ = SetBkMode(dc, TRANSPARENT);
            let _ = SetTextColor(dc, COLORREF(0));
            let mut wide: Vec<u16> = text.encode_utf16().collect();
            let mut rc = RECT {
                left: 20,
                top: 20,
                right: width - 20,
                bottom: height - 20,
            };
            let _ = DrawTextW(dc, &mut wide, &mut rc, DT_LEFT | DT_TOP | DT_NOPREFIX);
            let len = width as usize * height as usize * 4;
            let data = std::slice::from_raw_parts(bits as *const u8, len).to_vec();
            SelectObject(dc, old_font);
            let _ = DeleteObject(HGDIOBJ(font.0));
            SelectObject(dc, old);
            let _ = DeleteObject(HGDIOBJ(dib.0));
            let _ = DeleteDC(dc);
            Bgra {
                width: width as u32,
                height: height as u32,
                data,
            }
        }
    }

    #[test]
    fn local_ocr_reads_a_synthetic_canvas_and_maps_mixed_dpi_boxes() {
        let ocr = WinOcr::new();
        if !ocr.available() {
            eprintln!("skipped: no Windows OCR language is installed for this profile");
            return;
        }
        let mut ocr = ocr;
        let img = canvas(1280, 800, "Send");
        let jpeg = Jpeg::new().unwrap().encode(&img).unwrap();
        let lines = ocr.recognize(&jpeg, img.width, img.height).unwrap();
        let found = lines.iter().find(|l| l.text.to_lowercase().contains("send"));
        assert!(found.is_some(), "OCR should read the canvas text: {lines:?}");
        let line = found.unwrap();
        assert!(line.rect[2] > 0 && line.rect[3] > 0, "{:?}", line.rect);
        // Mixed DPI (150%): 1280x800 px of a 853.3x533.3 pt display region;
        // the box maps into global points and is still inside the display.
        let region = [0.0, 0.0, 853.3333, 533.3333];
        let g = ocr_global(line.rect, region, [img.width, img.height]);
        assert!(g[0] >= 0.0 && g[1] >= 0.0, "{g:?}");
        assert!(g[0] + g[2] <= 853.34 && g[1] + g[3] <= 533.34, "{g:?}");
        let mapped = freefall_client_core::plan::Mapping {
            region,
            frame: [img.width, img.height],
        };
        let frame = mapped.frame_rect(g);
        for (a, b) in frame.iter().zip(line.rect.iter()) {
            assert!((a - *b as f64).abs() < 0.01, "{frame:?} vs {:?}", line.rect);
        }
        // Markers: the copy is marked, every badge pixel lands on the box's
        // number, and the untouched frame still decodes.
        let mut painter = WinMarkers::new().unwrap();
        let marks: Vec<(u32, [i64; 4])> = lines.iter().enumerate().map(|(i, l)| (i as u32 + 1, l.rect)).collect();
        let marked = painter.draw(&jpeg, img.width, img.height, &marks).unwrap();
        assert_ne!(marked, jpeg, "the copy sent to the model is marked");
        let again = pixels(&bitmap(&marked).unwrap()).unwrap();
        let side = mark::badge_size(img.width, img.height);
        let (bx, by) = (
            line.rect[0] as usize + side as usize / 2,
            line.rect[1] as usize + side as usize / 2,
        );
        let i = by * img.width as usize * 4 + bx * 4;
        assert!(
            again.data[i + 2] > 150,
            "red marker over the box: {:?}",
            &again.data[i..i + 4]
        );
        // No marks: the JPEG is returned untouched.
        let plain = painter.draw(&jpeg, img.width, img.height, &[]).unwrap();
        assert_eq!(plain, jpeg);
    }
}
