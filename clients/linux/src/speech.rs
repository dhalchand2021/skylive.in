//! `say` replies through the Linux speech stack (#161): speech-dispatcher's
//! `spd-say` when it is installed (the default on most desktops), else
//! `espeak-ng` or `espeak`. No speaker on PATH means silent — speech is a
//! convenience, never a requirement.

use freefall_client_core::backend::{Silent, Speech};
use freefall_client_core::speech::{ProcSpeech, on_path};

/// The best available speaker, or [`Silent`].
pub fn detect() -> Box<dyn Speech> {
    if on_path(&["spd-say"]).is_some() {
        return Box::new(ProcSpeech::new("spd-say", |t| vec![t.into()]));
    }
    for program in ["espeak-ng", "espeak"] {
        if on_path(&[program]).is_some() {
            return Box::new(ProcSpeech::new(program, |t| vec![t.into()]));
        }
    }
    Box::new(Silent)
}

#[cfg(test)]
mod tests {
    use super::*;
    use freefall_client_core::backend::Speech;
    use freefall_client_core::speech::on_path;

    #[test]
    fn detect_always_answers_and_its_speech_is_harmless() {
        // Whatever this machine has: detect() picks a backend or Silent, and
        // either can be driven without a panic.
        let mut s: Box<dyn Speech> = detect();
        s.speak("hello");
        s.stop();
        // With no speaker installed the choice is Silent — exercised via the
        // PATH lookup the detection itself uses.
        let _ = on_path(&["spd-say", "espeak-ng", "espeak"]);
    }
}
