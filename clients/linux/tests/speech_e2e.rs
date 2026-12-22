//! Spoken `say` replies end to end, without audio: a scripted brain in
//! memory, the fake OS backends, and a stub `spd-say` on a private PATH
//! that records its argv and sleeps like a long utterance. Proves the
//! session queues each reply in order, a new request stops playback and
//! discards the queue, and Esc twice stops speech at once.
#![cfg(unix)]

use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::time::Duration;

use freefall_client_core::fakes;
use freefall_client_core::safety::{Decision, UserEvent, UserEventKind};
use freefall_client_core::transport::{Transport, mem_pair};
use freefall_client_core::{Client, ClientConfig};
use freefall_linux::speech::SystemSpeech;

const T: Duration = Duration::from_millis(200);

fn stub_spd_say(dir: &Path) -> (PathBuf, PathBuf) {
    let log = dir.join("spd-say.log");
    let pidfile = dir.join("spd-say.pid");
    let script = dir.join("spd-say");
    std::fs::write(
        &script,
        format!(
            "#!/bin/sh\nprintf '%s\\n' \"$*\" >> '{}'\nprintf '%s' \"$$\" > '{}'\nexec sleep 30\n",
            log.display(),
            pidfile.display()
        ),
    )
    .unwrap();
    std::fs::set_permissions(&script, std::fs::Permissions::from_mode(0o755)).unwrap();
    (log, pidfile)
}

fn wait_for(path: &Path, what: &str) -> String {
    for _ in 0..200 {
        if let Ok(text) = std::fs::read_to_string(path)
            && !text.is_empty()
        {
            return text;
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    panic!("{what} never appeared at {path:?}");
}

fn wait_for_lines(log: &Path, lines: usize) -> String {
    for _ in 0..200 {
        if let Ok(text) = std::fs::read_to_string(log)
            && text.lines().count() >= lines
        {
            return text;
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    panic!("stub log never reached {lines} lines");
}

fn stub_alive(pidfile: &Path) -> bool {
    let pid = wait_for(pidfile, "stub pid");
    Path::new(&format!("/proc/{}", pid.trim())).exists()
}

#[test]
fn say_replies_speak_through_spd_say_and_esc_twice_stops_them() {
    let dir = std::env::temp_dir().join(format!("freefall-speech-e2e-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).unwrap();
    let (log, pidfile) = stub_spd_say(&dir);

    let (client_end, mut brain) = mem_pair();
    let (backends, _handles) = fakes::backends(None);
    let voice = SystemSpeech::detect_in(dir.as_os_str()).unwrap();
    brain
        .send_text(
            r#"{"type":"session.created","id":"e","session":"s_1","ts":1.0,"data":{"session":"s_1","brain":"freefall/0.2"}}"#
                .into(),
        )
        .unwrap();
    let mut c =
        Client::new(ClientConfig::new("freefall-linux/0.1"), client_end, backends).with_speech(Some(Box::new(voice)));
    c.start(Duration::from_secs(1)).unwrap();
    let _ = brain.recv(T).unwrap(); // session.create

    // Each say reply is spoken as it arrives, text safely after `--`.
    let say = |brain: &mut freefall_client_core::transport::MemTransport, text: &str| {
        brain
            .send_text(format!(
                r#"{{"type":"say","id":"e","session":"s_1","ts":1.0,"data":{{"text":{}}}}}"#,
                serde_json::to_string(text).unwrap()
            ))
            .unwrap();
    };
    say(&mut brain, "It is the blue button.");
    c.pump(T).unwrap();
    assert_eq!(wait_for_lines(&log, 1), "--wait -- It is the blue button.\n");
    assert!(stub_alive(&pidfile), "the line is still playing");

    // A second reply queues behind it instead of replacing it.
    say(&mut brain, "Top right, next to Save.");
    c.pump(T).unwrap();
    std::thread::sleep(Duration::from_millis(100));
    assert_eq!(
        std::fs::read_to_string(&log).unwrap().lines().count(),
        1,
        "the queued line has not started yet"
    );

    // A new request stops the current utterance before it is sent.
    let first_pid = wait_for(&pidfile, "stub pid");
    c.send_text("another question").unwrap();
    assert!(
        !Path::new(&format!("/proc/{}", first_pid.trim())).exists(),
        "playback was stopped and the queue discarded"
    );
    std::thread::sleep(Duration::from_millis(100));
    assert_eq!(
        std::fs::read_to_string(&log).unwrap().lines().count(),
        1,
        "the discarded line never started"
    );
    let _ = brain.recv(T).unwrap(); // input.text.append

    // Esc twice stops speech at once.
    say(&mut brain, "-rf is spoken, not run");
    c.pump(T).unwrap();
    assert_eq!(
        wait_for_lines(&log, 2),
        "--wait -- It is the blue button.\n--wait -- -rf is spoken, not run\n"
    );
    assert!(stub_alive(&pidfile));
    let esc = |t| UserEvent {
        kind: UserEventKind::KeyDown { escape: true },
        tag: 0,
        t,
    };
    assert_eq!(c.on_user_event(esc(1.0)).unwrap(), Decision::Ignore);
    assert_eq!(c.on_user_event(esc(1.2)).unwrap(), Decision::KillAll);
    let pid = wait_for(&pidfile, "stub pid");
    assert!(
        !Path::new(&format!("/proc/{}", pid.trim())).exists(),
        "Esc twice killed the speaking child"
    );
    assert_eq!(c.said.len(), 3, "replies are still recorded for printing");

    let _ = std::fs::remove_dir_all(&dir);
}
