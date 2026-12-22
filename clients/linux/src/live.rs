//! The persistent Live session of the Linux client (`--live`).
//!
//! One connection stays open: microphone audio goes to the brain as 20 ms
//! PCM16 chunks, a screen frame about once a second, and the brain's Live
//! agent answers through the same command path as a typed task, so every
//! action still passes the brain's safety gate and this client's mode and
//! stop checks. Nothing here executes text from a transcript.

use std::time::{Duration, Instant};

use freefall_client_core::protocol::BrainEvent;
use freefall_client_core::session::Client;
use freefall_client_core::transport::Transport;

use crate::audio::AudioSource;

/// Timings of a Live session. Tests shorten them.
#[derive(Debug, Clone, Copy)]
pub struct LiveTimings {
    /// How long the brain may take to answer `live.start`.
    pub ack: Duration,
    /// Screen refresh interval.
    pub frame_every: Duration,
    /// How long shutdown waits for the brain's `live.state off`.
    pub stop_wait: Duration,
    /// One wait for a brain message per loop turn.
    pub poll: Duration,
}

impl Default for LiveTimings {
    fn default() -> Self {
        LiveTimings {
            ack: Duration::from_secs(15),
            frame_every: Duration::from_secs(1),
            stop_wait: Duration::from_secs(2),
            poll: Duration::from_millis(15),
        }
    }
}

/// Audio chunks sent per loop turn at most, so a backlog never starves the
/// brain's messages or the stop checks.
const MAX_CHUNKS_PER_TURN: usize = 16;
/// Local notes kept for a long session.
const KEEP_NOTES: usize = 64;
const MAX_TEXT: usize = 400;

/// Text from the brain or a model, made safe to print: control characters
/// (including terminal escapes) are removed and the length is capped.
pub fn clean(text: &str) -> String {
    let mut out: String = text
        .chars()
        .map(|c| if c == '\n' || c == '\t' { ' ' } else { c })
        .filter(|c| !c.is_control())
        .take(MAX_TEXT)
        .collect();
    if text.chars().count() > MAX_TEXT {
        out.push('…');
    }
    out
}

/// The terminal line for a Live event, or `None` when it is not shown. Only
/// final transcripts print (the brain sends accumulated text, so partial ones
/// would repeat). Provider error bodies are never printed.
pub fn format_event(event: &BrainEvent) -> Option<String> {
    match event {
        BrainEvent::LiveState(s) => Some(match (s.on, &s.error) {
            (true, _) => "live.state on".to_string(),
            (false, Some(_)) => "live.state off (the Live model reported an error)".to_string(),
            (false, None) => "live.state off".to_string(),
        }),
        BrainEvent::LiveActivity(a) => Some(format!(
            "live.activity {} {}{}",
            clean(&a.who),
            if a.active { "active" } else { "inactive" },
            if a.interrupted == Some(true) {
                " (interrupted)"
            } else {
                ""
            }
        )),
        BrainEvent::LiveTranscript(t) if t.is_final == Some(true) => {
            Some(format!("live.transcript {} final: {}", clean(&t.role), clean(&t.text)))
        }
        _ => None,
    }
}

/// Run one Live session on a client whose `session.created` has arrived.
///
/// Order: first screen frame, `live.start`, wait for `live.state on`, only
/// then start the microphone (`start_mic`), then the loop. A stop (Ctrl-C,
/// the stop shortcut, Esc twice) or the brain turning Live off ends it; the
/// microphone is dropped first, then `live.stop` is sent.
pub fn run_live<T: Transport>(
    c: &mut Client<T>,
    provider: Option<String>,
    start_mic: impl FnOnce() -> Result<Box<dyn AudioSource>, String>,
    timings: LiveTimings,
    mut output: impl FnMut(String),
) -> Result<(), String> {
    c.poll_user()?;
    if c.stopped() {
        output("stopped".into());
        return Ok(());
    }
    if !c.capture_once()? {
        return Err("no first screen frame; Live needs one before it starts".into());
    }
    c.start_live(provider)?;
    if let Err(e) = wait_for_live_on(c, timings.ack, &mut output) {
        finish(c, timings, &mut output, false);
        return Err(e);
    }
    // A stop that arrived while the brain answered must win over opening the microphone.
    if let Err(e) = c.poll_user() {
        finish(c, timings, &mut output, false);
        return Err(e);
    }
    if c.stopped() {
        output("stopped".into());
        finish(c, timings, &mut output, true);
        return Ok(());
    }
    let mut mic = match start_mic() {
        Ok(m) => m,
        Err(e) => {
            finish(c, timings, &mut output, true);
            return Err(e);
        }
    };
    let result = live_loop(c, mic.as_mut(), timings, &mut output);
    drop(mic); // the microphone stops before anything else is sent
    finish(c, timings, &mut output, true);
    result
}

fn wait_for_live_on<T: Transport>(
    c: &mut Client<T>,
    ack: Duration,
    output: &mut impl FnMut(String),
) -> Result<(), String> {
    let deadline = Instant::now() + ack;
    while Instant::now() < deadline {
        c.poll_user()?;
        if c.stopped() {
            return Err("stopped before Live started".into());
        }
        let left = deadline.saturating_duration_since(Instant::now());
        if let Some(event) = c.pump(left.min(Duration::from_millis(100)))? {
            if let Some(line) = format_event(&event) {
                output(line);
            }
            if let BrainEvent::LiveState(s) = &event {
                if s.on {
                    if let Some(rate) = s.audio_rate
                        && rate != crate::audio::SAMPLE_RATE
                    {
                        return Err(format!(
                            "the brain wants {rate} Hz audio; this client sends {} Hz",
                            crate::audio::SAMPLE_RATE
                        ));
                    }
                    return Ok(());
                }
                // The provider's own error text can hold secrets: never repeat it.
                return Err(match &s.error {
                    Some(_) => "Live did not start: the brain reported an error (see the brain's own log)".into(),
                    None => "Live did not start".into(),
                });
            }
        }
    }
    Err("the brain did not start Live in time".into())
}

fn live_loop<T: Transport>(
    c: &mut Client<T>,
    mic: &mut dyn AudioSource,
    timings: LiveTimings,
    output: &mut impl FnMut(String),
) -> Result<(), String> {
    let mut last_frame = Instant::now();
    loop {
        c.poll_user()?;
        if c.stopped() {
            output("stopped".into());
            return Ok(());
        }
        for _ in 0..MAX_CHUNKS_PER_TURN {
            c.poll_user()?;
            if c.stopped() {
                output("stopped".into());
                return Ok(()); // nothing more is read or answered after a stop
            }
            match mic.try_chunk()? {
                Some(chunk) => c.send_audio(&chunk)?,
                None => break,
            }
        }
        let event = c.pump(timings.poll)?;
        if c.stopped() {
            output("stopped".into());
            return Ok(());
        }
        if let Some(event) = &event {
            if let Some(line) = format_event(event) {
                output(line);
            }
            if let BrainEvent::LiveState(s) = event
                && !s.on
            {
                return match s.error {
                    Some(_) => Err("Live ended: the brain reported an error".into()),
                    None => Ok(()),
                };
            }
        }
        // Show what the agent did and said as it happens; draining also keeps
        // a long session's memory bounded.
        for r in c.results.drain(..) {
            output(format!(
                "{} ok={} {}",
                r.cmd_id,
                r.ok,
                r.error.as_deref().map(clean).unwrap_or_default()
            ));
        }
        for said in c.said.drain(..) {
            output(format!("say: {}", clean(&said)));
        }
        if last_frame.elapsed() >= timings.frame_every {
            // No frame means the target went away or the capture guard tripped:
            // never keep listening while the screen has stopped.
            if !c.capture_once()? {
                if c.stopped() {
                    output("stopped".into());
                    return Ok(());
                }
                return Err("screen sharing ended; stopping Live".into());
            }
            last_frame = Instant::now();
        }
        c.trim_notes(KEEP_NOTES);
    }
}

/// Ask the brain to stop Live and, if `wait_ack`, wait briefly for its answer.
/// Only the Live state is read: no command, query or confirmation is run
/// while ending. Errors here are ignored: the session is ending.
fn finish<T: Transport>(c: &mut Client<T>, timings: LiveTimings, output: &mut impl FnMut(String), wait_ack: bool) {
    if !c.live_requested() {
        return;
    }
    let was_on = c.live_on();
    if c.stop_live().is_err() || !wait_ack || !was_on {
        return;
    }
    let deadline = Instant::now() + timings.stop_wait;
    while Instant::now() < deadline {
        match c.pump_shutdown(Duration::from_millis(50)) {
            Ok(Some(event)) => {
                if let Some(line) = format_event(&event) {
                    output(line);
                }
                if matches!(event, BrainEvent::LiveState(ref s) if !s.on) {
                    return;
                }
            }
            Ok(None) => {}
            Err(_) => return,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use freefall_client_core::protocol::{LiveActivity, LiveState, LiveTranscript};

    #[test]
    fn clean_removes_terminal_controls_and_caps_length() {
        assert_eq!(clean("a\u{1b}[31mb\u{7}\nc"), "a[31mb c");
        let long = "x".repeat(MAX_TEXT + 50);
        let out = clean(&long);
        assert!(out.ends_with('…') && out.chars().count() == MAX_TEXT + 1);
    }

    #[test]
    fn only_final_transcripts_and_state_lines_print() {
        let t = |is_final| {
            BrainEvent::LiveTranscript(LiveTranscript {
                role: "user".into(),
                text: "open it".into(),
                is_final,
            })
        };
        assert_eq!(
            format_event(&t(Some(true))).as_deref(),
            Some("live.transcript user final: open it")
        );
        assert_eq!(format_event(&t(Some(false))), None);
        assert_eq!(format_event(&t(None)), None);
        let a = BrainEvent::LiveActivity(LiveActivity {
            who: "user".into(),
            active: true,
            interrupted: None,
        });
        assert_eq!(format_event(&a).as_deref(), Some("live.activity user active"));
    }

    #[test]
    fn provider_error_text_is_never_printed() {
        let s = BrainEvent::LiveState(LiveState {
            on: false,
            provider: None,
            fps: None,
            audio_rate: None,
            error: Some("key sk-secret rejected".into()),
        });
        let line = format_event(&s).unwrap();
        assert!(!line.contains("sk-secret"));
    }

    use std::cell::Cell;
    use std::rc::Rc;

    use freefall_client_core::fakes;
    use freefall_client_core::media;
    use freefall_client_core::safety::{UserEvent, UserEventKind};
    use freefall_client_core::session::ClientConfig;
    use freefall_client_core::transport::{Incoming, MemTransport, mem_pair};
    use serde_json::{Value, json};

    use crate::audio::{CHUNK_BYTES, SyntheticMic};
    use freefall_client_core::privacy::TargetBinding;

    const APP: TargetBinding = TargetBinding {
        pid: 4242,
        start_time: 1,
    };

    fn fast() -> LiveTimings {
        LiveTimings {
            ack: Duration::from_millis(300),
            frame_every: Duration::from_millis(40),
            stop_wait: Duration::from_millis(60),
            poll: Duration::from_millis(5),
        }
    }

    fn say(brain: &mut MemTransport, kind: &str, data: Value) {
        let env = json!({"type": kind, "id": "evt_b", "session": "s_1", "ts": 1.0, "data": data});
        brain.send_text(env.to_string()).unwrap();
    }

    fn client() -> (Client<MemTransport>, MemTransport) {
        let (client_end, mut brain) = mem_pair();
        let (backends, _) = fakes::backends(None);
        let mut cfg = ClientConfig::new("freefall-linux/0.1");
        cfg.live = true;
        say(
            &mut brain,
            "session.created",
            json!({"session": "s_1", "brain": "freefall/0.2"}),
        );
        let mut c = Client::new(cfg, client_end, backends);
        c.start(Duration::from_secs(1)).unwrap();
        (c, brain)
    }

    /// Everything the client sent: text event types and the kinds of binary frames.
    fn sent(brain: &mut MemTransport) -> (Vec<String>, Vec<(u8, Vec<u8>)>) {
        let (mut texts, mut media_frames) = (Vec::new(), Vec::new());
        while let Some(m) = brain.recv(Duration::from_millis(10)).unwrap() {
            match m {
                Incoming::Text(t) => texts.push(
                    serde_json::from_str::<Value>(&t).unwrap()["type"]
                        .as_str()
                        .unwrap()
                        .to_string(),
                ),
                Incoming::Binary(b) => {
                    let (kind, _, _, payload) = media::decode(&b).unwrap();
                    media_frames.push((kind as u8, payload.to_vec()));
                }
                Incoming::Closed => break,
            }
        }
        (texts, media_frames)
    }

    /// A microphone that notes when it is dropped.
    struct Watched {
        inner: SyntheticMic,
        dropped: Rc<Cell<bool>>,
        fail_after: Option<usize>,
        given: usize,
    }

    impl AudioSource for Watched {
        fn try_chunk(&mut self) -> Result<Option<Vec<u8>>, String> {
            if self.fail_after == Some(self.given) {
                return Err("the microphone stopped".into());
            }
            let c = self.inner.try_chunk()?;
            if c.is_some() {
                self.given += 1;
            }
            Ok(c)
        }
    }

    impl Drop for Watched {
        fn drop(&mut self) {
            self.dropped.set(true);
        }
    }

    fn mic(chunks: u32, dropped: &Rc<Cell<bool>>, fail_after: Option<usize>) -> Box<dyn AudioSource> {
        Box::new(Watched {
            inner: SyntheticMic::utterances(chunks * 20, 0, 1),
            dropped: dropped.clone(),
            fail_after,
            given: 0,
        })
    }

    #[test]
    fn live_streams_audio_and_frames_and_ends_when_the_brain_turns_live_off() {
        let (mut c, mut brain) = client();
        say(&mut brain, "live.state", json!({"on": true, "audio_rate": 24000}));
        say(&mut brain, "live.activity", json!({"who": "user", "active": true}));
        say(
            &mut brain,
            "live.transcript",
            json!({"role": "user", "text": "open it", "final": true}),
        );
        say(
            &mut brain,
            "live.transcript",
            json!({"role": "user", "text": "open", "final": false}),
        );
        let off = std::thread::spawn(move || {
            std::thread::sleep(Duration::from_millis(150));
            say(&mut brain, "live.state", json!({"on": false}));
            brain
        });
        let dropped = Rc::new(Cell::new(false));
        let mut lines = Vec::new();
        let d = dropped.clone();
        run_live(&mut c, None, move || Ok(mic(4, &d, None)), fast(), |l| lines.push(l)).unwrap();
        let mut brain = off.join().unwrap();
        assert!(dropped.get(), "the microphone is dropped at the end");
        assert!(lines.contains(&"live.state on".to_string()), "{lines:?}");
        assert!(
            lines.contains(&"live.transcript user final: open it".to_string()),
            "{lines:?}"
        );
        assert!(
            !lines.iter().any(|l| l.ends_with(": open")),
            "partial transcripts do not print"
        );
        let (texts, frames) = sent(&mut brain);
        assert!(texts.contains(&"live.start".to_string()));
        assert!(!texts.contains(&"input.audio.end".to_string()));
        let audio: Vec<_> = frames.iter().filter(|(k, _)| *k == 2).collect();
        assert_eq!(audio.len(), 4, "every chunk of the microphone reaches the brain");
        assert!(audio.iter().all(|(_, p)| p.len() == CHUNK_BYTES));
        assert!(
            frames.iter().filter(|(k, _)| *k == 1).count() >= 2,
            "the screen refreshes"
        );
        assert!(
            !texts.contains(&"live.stop".to_string()),
            "the brain already turned Live off"
        );
    }

    #[test]
    fn a_live_start_that_fails_never_opens_the_microphone() {
        let (mut c, mut brain) = client();
        say(
            &mut brain,
            "live.state",
            json!({"on": false, "error": "no API key sk-secret"}),
        );
        let opened = Rc::new(Cell::new(false));
        let o = opened.clone();
        let mut lines = Vec::new();
        let err = run_live(
            &mut c,
            None,
            move || {
                o.set(true);
                Ok(Box::new(SyntheticMic::utterances(20, 0, 1)) as Box<dyn AudioSource>)
            },
            fast(),
            |l| lines.push(l),
        )
        .unwrap_err();
        assert!(err.starts_with("Live did not start"), "{err}");
        assert!(!opened.get());
        assert!(!lines.iter().any(|l| l.contains("sk-secret")), "{lines:?}");
    }

    #[test]
    fn a_silent_brain_times_out_without_opening_the_microphone() {
        let (mut c, _brain) = client();
        let opened = Rc::new(Cell::new(false));
        let o = opened.clone();
        let err = run_live(
            &mut c,
            None,
            move || {
                o.set(true);
                Ok(Box::new(SyntheticMic::utterances(20, 0, 1)) as Box<dyn AudioSource>)
            },
            fast(),
            |_| {},
        )
        .unwrap_err();
        assert!(err.contains("did not start Live in time"), "{err}");
        assert!(!opened.get());
    }

    #[test]
    fn a_wrong_audio_rate_is_refused_before_the_microphone_opens() {
        let (mut c, mut brain) = client();
        say(&mut brain, "live.state", json!({"on": true, "audio_rate": 16000}));
        let err = run_live(&mut c, None, || Err("must not open".into()), fast(), |_| {}).unwrap_err();
        assert!(err.contains("16000"), "{err}");
    }

    #[test]
    fn a_stop_drops_the_microphone_then_tells_the_brain() {
        let (mut c, mut brain) = client();
        say(&mut brain, "live.state", json!({"on": true, "audio_rate": 24000}));
        let polls = Rc::new(Cell::new(0));
        let p = polls.clone();
        c.set_user_monitor(Box::new(move || {
            p.set(p.get() + 1);
            if p.get() < 6 {
                return Vec::new();
            }
            let esc = UserEvent {
                kind: UserEventKind::KeyDown { escape: true },
                tag: 0,
                t: 1.0,
            };
            vec![esc, esc]
        }));
        let dropped = Rc::new(Cell::new(false));
        let d = dropped.clone();
        let mut lines = Vec::new();
        run_live(&mut c, None, move || Ok(mic(40, &d, None)), fast(), |l| lines.push(l)).unwrap();
        assert!(dropped.get());
        assert!(lines.contains(&"stopped".to_string()), "{lines:?}");
        let (texts, _) = sent(&mut brain);
        assert_eq!(texts.last().map(String::as_str), Some("live.stop"), "{texts:?}");
    }

    #[test]
    fn a_lost_microphone_ends_the_session_and_stops_live() {
        let (mut c, mut brain) = client();
        say(&mut brain, "live.state", json!({"on": true, "audio_rate": 24000}));
        let dropped = Rc::new(Cell::new(false));
        let d = dropped.clone();
        let err = run_live(&mut c, None, move || Ok(mic(40, &d, Some(3))), fast(), |_| {}).unwrap_err();
        assert!(err.contains("microphone"), "{err}");
        assert!(dropped.get());
        let (texts, frames) = sent(&mut brain);
        assert_eq!(frames.iter().filter(|(k, _)| *k == 2).count(), 3);
        assert!(texts.contains(&"live.stop".to_string()));
    }

    #[test]
    fn live_survives_a_finished_task_and_shows_what_the_agent_did() {
        let (mut c, mut brain) = client();
        say(&mut brain, "live.state", json!({"on": true, "audio_rate": 24000}));
        say(
            &mut brain,
            "task.updated",
            json!({"task_id": 1, "state": "done", "title": "t"}),
        );
        say(&mut brain, "say", json!({"text": "Done \u{1b}[31mnow"}));
        say(
            &mut brain,
            "computer.commands",
            json!({"cmds": [{"cmd_id": "c1", "line": "click 10 10", "frame_seq": 1, "mode": "dry-run"}]}),
        );
        let off = std::thread::spawn(move || {
            std::thread::sleep(Duration::from_millis(150));
            say(&mut brain, "live.state", json!({"on": false}));
            brain
        });
        let dropped = Rc::new(Cell::new(false));
        let d = dropped.clone();
        let mut lines = Vec::new();
        run_live(&mut c, None, move || Ok(mic(2, &d, None)), fast(), |l| lines.push(l)).unwrap();
        off.join().unwrap();
        assert!(lines.iter().any(|l| l == "say: Done [31mnow"), "{lines:?}");
        assert!(lines.iter().any(|l| l.starts_with("c1 ")), "{lines:?}");
        assert!(c.results.is_empty() && c.said.is_empty(), "shown lines are not kept");
    }

    #[test]
    fn a_queued_command_is_not_run_while_live_shuts_down() {
        let (mut c, mut brain) = client();
        say(&mut brain, "live.state", json!({"on": true, "audio_rate": 24000}));
        say(
            &mut brain,
            "computer.commands",
            json!({"cmds": [{"cmd_id": "late", "line": "click 10 10", "frame_seq": 1, "mode": "dry-run"}]}),
        );
        // The microphone fails on its first read, before any queued event is handled.
        let dropped = Rc::new(Cell::new(false));
        let d = dropped.clone();
        let err = run_live(&mut c, None, move || Ok(mic(40, &d, Some(0))), fast(), |_| {}).unwrap_err();
        assert!(err.contains("microphone"), "{err}");
        let (texts, _) = sent(&mut brain);
        assert!(texts.contains(&"live.stop".to_string()), "{texts:?}");
        assert!(
            !texts.contains(&"computer.command.results".to_string()),
            "no command is answered or run during shutdown: {texts:?}"
        );
    }

    #[test]
    fn live_ends_when_the_private_target_goes_away() {
        let (client_end, mut brain) = mem_pair();
        let (backends, h) = fakes::backends(Some(APP));
        let mut cfg = ClientConfig::new("freefall-linux/0.1");
        cfg.live = true;
        cfg.scope = freefall_client_core::privacy::CaptureScope::Private {
            display: 1,
            binding: APP,
            name: "FixtureApp".into(),
        };
        say(
            &mut brain,
            "session.created",
            json!({"session": "s_1", "brain": "freefall/0.2"}),
        );
        say(&mut brain, "live.state", json!({"on": true, "audio_rate": 24000}));
        let mut c = Client::new(cfg, client_end, backends);
        c.start(Duration::from_secs(1)).unwrap();
        let polls = Rc::new(Cell::new(0));
        let p = polls.clone();
        c.set_user_monitor(Box::new(move || {
            p.set(p.get() + 1);
            if p.get() == 8 {
                h.alive.borrow_mut().clear(); // the app exits
            }
            Vec::new()
        }));
        let dropped = Rc::new(Cell::new(false));
        let d = dropped.clone();
        let err = run_live(&mut c, None, move || Ok(mic(4000, &d, None)), fast(), |_| {}).unwrap_err();
        assert!(err.contains("screen sharing ended"), "{err}");
        assert!(dropped.get(), "the microphone is released");
        let (texts, _) = sent(&mut brain);
        assert!(texts.contains(&"live.stop".to_string()), "{texts:?}");
    }

    #[test]
    fn a_brain_error_after_start_is_a_failure_without_its_text() {
        let (mut c, mut brain) = client();
        say(&mut brain, "live.state", json!({"on": true, "audio_rate": 24000}));
        let off = std::thread::spawn(move || {
            std::thread::sleep(Duration::from_millis(100));
            say(
                &mut brain,
                "live.state",
                json!({"on": false, "error": "token sk-secret rejected"}),
            );
            brain
        });
        let dropped = Rc::new(Cell::new(false));
        let d = dropped.clone();
        let err = run_live(&mut c, None, move || Ok(mic(4000, &d, None)), fast(), |_| {}).unwrap_err();
        off.join().unwrap();
        assert!(err.contains("reported an error") && !err.contains("sk-secret"), "{err}");
    }
}
