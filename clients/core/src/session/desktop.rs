//! One Windows desktop request. Private pipes carry UI events. Credentials,
//! JPEGs, AX trees and the contents of typed commands never go to the UI.
use super::*;
use crate::disclosure;
use crate::media::{MediaKind, decode, encode as packet};
use crate::runner::Args;
use crate::transport::WsTransport;
use std::io::{self, BufRead};
use std::sync::mpsc::{self, TryRecvError};

fn emit(kind: &str, data: Value) {
    println!("{}", json!({"type":kind,"data":data}));
}

fn audio(hex: &str) -> Result<Vec<u8>, String> {
    if !hex.is_ascii() || hex.is_empty() || hex.len() > 96000 || hex.len() % 4 != 0 {
        return Err("Invalid PCM chunk".into());
    }
    (0..hex.len())
        .step_by(2)
        .map(|i| u8::from_str_radix(&hex[i..i + 2], 16).map_err(|_| "Invalid audio".into()))
        .collect()
}

fn decision(msg: &Value, id: &str, deadline: Instant) -> Option<bool> {
    (msg["id"].as_str() == Some(id)).then(|| msg["approve"] == true && Instant::now() < deadline)
}

fn finish(c: &mut Client<WsTransport>, id: String, approved: bool) -> Result<(), String> {
    c.poll_user()?;
    c.send(
        ev::CONFIRM_REPLY,
        &ConfirmReply {
            confirm_id: id,
            approved: approved && !c.stopped(),
        },
    )
}

pub fn run(
    name: &str,
    args: Args,
    backends: Backends,
    target: Option<TargetBinding>,
    monitor: UserMonitor,
) -> Result<(), String> {
    let mut cfg = ClientConfig::new(name);
    cfg.mode = args.mode;
    cfg.owner_token = Some(owner::from_env(&args.brain).ok_or("The desktop must start its own brain")?);
    if let Some(app) = &args.private {
        let binding = target.ok_or("Select a running app")?;
        let displays = backends.capture.displays();
        let display = match displays.as_slice() {
            [one] => one.id,
            _ => privacy::private_display(binding, &displays, &backends.capture.windows())
                .ok_or("No visible target window")?,
        };
        cfg.scope = CaptureScope::Private {
            display,
            binding,
            name: app.clone(),
        };
    }
    if cfg.mode == Mode::Drive || (cfg.mode == Mode::Background && target.is_none()) {
        return Err("This mode needs a supported target".into());
    }
    let transport = WsTransport::connect(&args.brain, Duration::from_secs(5))?;
    let mut c = Client::new(cfg, transport, backends);
    c.set_user_monitor(monitor);
    let created = c.start(Duration::from_secs(8))?;
    let (tx, rx) = mpsc::sync_channel(64);
    std::thread::spawn(move || {
        for line in io::stdin().lock().lines().map_while(Result::ok) {
            let Ok(message) = serde_json::from_str::<Value>(&line) else {
                break;
            };
            if tx.send(message).is_err() {
                break;
            }
        }
    });
    emit(
        "ready",
        json!({"provider":created.provider,"disclosure":disclosure::line(&created,&disclosure::env_base_url)}),
    );
    let request = rx
        .recv_timeout(Duration::from_secs(90))
        .map_err(|_| "No sharing decision")?;
    let live = request["live"] == true;
    let voice = request["voice"] == true;
    if request["start"] != true || (args.fake && (live || voice)) {
        return Ok(());
    }
    c.poll_user()?;
    if !c.capture_once()? {
        return Err("No frame available. Check that the shared app is visible.".into());
    }
    let mut captured = Instant::now();
    if live {
        c.send(
            ev::LIVE_START,
            &json!({"provider":"gemini-live:gemini-live-1","speak":true}),
        )?;
    } else if voice {
        emit("record", Value::Null);
    } else {
        let text = request["text"]
            .as_str()
            .filter(|s| !s.trim().is_empty())
            .ok_or("Empty request")?;
        c.send_text(text)?;
    }
    let mut pending: Option<(String, Instant)> = None;
    let mut active = None;
    let mut seq = 0;
    let mut recording = voice;
    let mut live_ready = false;
    let mut announced = 0;
    loop {
        c.poll_user()?;
        if c.stopped() {
            emit("stopped", Value::Null);
            return Ok(());
        }
        if pending.as_ref().is_some_and(|(_, until)| Instant::now() >= *until) {
            let (id, _) = pending.take().unwrap();
            finish(&mut c, id, false)?;
            emit("expired", Value::Null);
        }
        match rx.try_recv() {
            Err(TryRecvError::Disconnected) => return Ok(()),
            Err(TryRecvError::Empty) => {}
            Ok(msg) => {
                if msg["stop"] == true {
                    if live {
                        c.send(ev::LIVE_STOP, &json!({}))?;
                    }
                    return Ok(());
                }
                if let Some((id, until)) = &pending
                    && let Some(approved) = decision(&msg, id, *until)
                {
                    finish(&mut c, id.clone(), approved)?;
                    pending = None;
                }
                if recording || live_ready {
                    if let Some(chunk) = msg["pcm"].as_str() {
                        seq += 1;
                        c.t.send_binary(packet(MediaKind::AudioIn, c.now(), seq, &audio(chunk)?))?;
                    }
                    if recording && msg["end"] == true {
                        recording = false;
                        c.send(ev::INPUT_AUDIO_END, &json!({}))?;
                    }
                }
            }
        }
        if captured.elapsed() >= Duration::from_millis(500) && pending.is_none() {
            if !c.capture_once()? {
                return Err("Screen no longer available. Check the shared window.".into());
            }
            captured = Instant::now();
        }
        match c.t.recv(Duration::from_millis(20))? {
            None => c.run_queue()?,
            Some(Incoming::Closed) => return Err(closed(c.t.close_reason())),
            Some(Incoming::Binary(bytes)) => {
                if live_ready && let Ok((MediaKind::VoiceOut, _, _, pcm)) = decode(&bytes) {
                    emit("speaker", json!(pcm));
                }
            }
            Some(Incoming::Text(raw)) => {
                let event = BrainEvent::parse(&raw)?;
                let env: Envelope = serde_json::from_str(&raw).map_err(|e| e.to_string())?;
                if let BrainEvent::ConfirmRequest(r) = &event {
                    if pending.is_some() {
                        finish(&mut c, r.confirm_id.clone(), false)?;
                    } else {
                        let seconds = r.countdown_s.clamp(0.0, 60.0);
                        pending = Some((r.confirm_id.clone(), Instant::now() + Duration::from_secs_f64(seconds)));
                        emit(&env.kind, env.data);
                    }
                    continue;
                }
                c.handle(&event)?;
                match event {
                    BrainEvent::Commands(batch) => {
                        for cmd in batch.cmds {
                            let verb = cmd.line.split_whitespace().next().unwrap_or_default();
                            emit("step", json!({"id":cmd.cmd_id,"verb":verb}));
                        }
                    }
                    BrainEvent::TaskUpdated(t) => {
                        if !live && t.state == "active" && active.is_none() {
                            active = Some(t.task_id.clone());
                        }
                        if live || active.as_ref() == Some(&t.task_id) {
                            emit(&env.kind, env.data);
                            if !live && matches!(t.state.as_str(), "done" | "stopped") {
                                return Ok(());
                            }
                        }
                    }
                    BrainEvent::Error(e) => {
                        emit(&env.kind, env.data);
                        if (!live && active.is_none())
                            || matches!(
                                e.code.as_str(),
                                "missing_key" | "dry_run_only" | "audio" | "audio_empty" | "instant" | "audio_busy"
                            )
                        {
                            return Ok(());
                        }
                    }
                    _ if env.kind == ev::LIVE_STATE => {
                        live_ready = live && env.data["on"] == true;
                        emit(&env.kind, env.data);
                        if !live_ready {
                            return Ok(());
                        }
                    }
                    _ if matches!(
                        env.kind.as_str(),
                        ev::LABEL_UPDATED
                            | ev::SAY
                            | ev::CLOCK_REPORT
                            | ev::LIVE_TRANSCRIPT
                            | ev::LIVE_ACTIVITY
                            | ev::INK_DRAW
                    ) =>
                    {
                        emit(&env.kind, env.data)
                    }
                    _ => {}
                }
            }
        }
        for result in &c.results[announced..] {
            emit(
                "result",
                json!({"id":result.cmd_id,"ok":result.ok,"error":result.error}),
            );
        }
        announced = c.results.len();
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_explicit_unexpired_matching_approvals_count() {
        let deadline = Instant::now() + Duration::from_secs(10);
        let yes = json!({"id":"one","approve":true});
        assert_eq!(decision(&yes, "one", deadline), Some(true));
        assert_eq!(decision(&yes, "two", deadline), None);
        assert_eq!(decision(&yes, "one", Instant::now()), Some(false));
        for invalid in [json!(false), json!("true"), json!(1), Value::Null] {
            assert_eq!(
                decision(&json!({"id":"one","approve":invalid}), "one", deadline),
                Some(false)
            );
        }
    }

    #[test]
    fn pcm_requires_complete_bounded_samples() {
        assert_eq!(audio("ff00AB01").unwrap(), [255, 0, 171, 1]);
        for bad in ["", "aa", "zzzz", "éé", &"a".repeat(96004)] {
            assert!(audio(bad).is_err());
        }
    }
}
