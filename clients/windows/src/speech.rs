//! `say` replies through the Windows speech API (#161). System.Speech is the
//! speech API every Windows has had since Vista; Freefall drives it through
//! a short-lived PowerShell process so the client takes no new crate or COM
//! dependency. `stop` kills the process, silencing it mid-word. PowerShell
//! is always present on Windows 10/11; spawn failures are swallowed like
//! every speech error (a say line still reaches stdout).

use freefall_client_core::backend::Speech;
use freefall_client_core::speech::ProcSpeech;

/// The text is passed as data to a fixed script: PowerShell's parser also
/// treats U+2018/U+2019 and friends as string delimiters, so doubling `'`
/// cannot carry arbitrary text — a curly apostrophe failed to parse before
/// speech started. base64's alphabet has no delimiter characters.
fn args(text: &str) -> Vec<String> {
    vec![
        "-NoProfile".into(),
        "-NonInteractive".into(),
        "-Command".into(),
        format!(
            "Add-Type -AssemblyName System.Speech; \
             (New-Object System.Speech.Synthesis.SpeechSynthesizer)\
             .Speak([System.Text.Encoding]::UTF8.GetString(\
             [System.Convert]::FromBase64String('{}')))",
            base64(text.as_bytes())
        ),
    ]
}

fn base64(bytes: &[u8]) -> String {
    const ALPHA: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity(bytes.len().div_ceil(3) * 4);
    for chunk in bytes.chunks(3) {
        let n = chunk.iter().fold(0u32, |n, b| (n << 8) | u32::from(*b)) << (8 * (3 - chunk.len()));
        for i in 0..=chunk.len() {
            out.push(ALPHA[(n >> (18 - 6 * i)) as usize & 63] as char);
        }
        out.extend(std::iter::repeat_n('=', 3 - chunk.len()));
    }
    out
}

pub fn system() -> Box<dyn Speech> {
    Box::new(ProcSpeech::new("powershell", args))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_text_is_passed_as_data_to_a_fixed_script() {
        // The script is fixed and the text arrives as base64, so no character
        // in the text can reach PowerShell's parser: the straight quote that
        // needed doubling before, and the curly U+2019 it could not survive.
        for (text, b64) in [
            ("it's done", "aXQncyBkb25l"),
            ("it’s done", "aXTigJlzIGRvbmU="),
            ("L’app est ouverte", "TOKAmWFwcCBlc3Qgb3V2ZXJ0ZQ=="),
            ("Ready 🚀", "UmVhZHkg8J+agA=="),
        ] {
            let script = &args(text)[3];
            assert!(script.contains(&format!("FromBase64String('{b64}')")), "{script}");
            assert!(!script.contains(text), "{script}");
            assert!(script.contains("System.Speech"));
        }
    }

    #[test]
    fn base64_pads_partial_chunks() {
        assert_eq!(base64(b""), "");
        assert_eq!(base64(b"f"), "Zg==");
        assert_eq!(base64(b"fo"), "Zm8=");
        assert_eq!(base64(b"foo"), "Zm9v");
        assert_eq!(base64(b"foob"), "Zm9vYg==");
    }
}
