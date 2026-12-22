use std::net::TcpListener;
use std::process::Command;

/// The menu entry runs the client with no arguments. Without --text it only
/// checks the connection: it must not build the real screen backends (on
/// Wayland that opens the screen-share dialog) before it even reaches the
/// brain. With no brain listening, the only error is the connection's.
#[test]
fn a_run_without_text_builds_no_screen_backend() {
    let port = TcpListener::bind("127.0.0.1:0").unwrap().local_addr().unwrap().port();
    let out = Command::new(env!("CARGO_BIN_EXE_freefall-linux"))
        .args(["--brain", &format!("ws://127.0.0.1:{port}/v1/session")])
        .env_remove("DISPLAY")
        .env_remove("WAYLAND_DISPLAY")
        .output()
        .unwrap();
    let stderr = String::from_utf8_lossy(&out.stderr);
    assert_eq!(out.status.code(), Some(1), "{stderr}");
    assert!(stderr.contains("cannot reach the brain"), "{stderr}");
    assert!(!stderr.contains("Freefall is sharing"), "{stderr}");
}

/// With --text, even a dry run can open the Wayland screen-share dialog.
/// A bad destination must fail before the client looks for a desktop.
#[test]
fn a_task_rejects_port_zero_before_opening_the_screen_backend() {
    for authority in ["127.0.0.1:0", "[::1]:0000"] {
        let out = Command::new(env!("CARGO_BIN_EXE_freefall-linux"))
            .args(["--brain", &format!("ws://{authority}/v1/session"), "--text", "fixture"])
            .env_remove("DISPLAY")
            .env_remove("WAYLAND_DISPLAY")
            .env_remove("XDG_SESSION_TYPE")
            .output()
            .unwrap();
        let stderr = String::from_utf8_lossy(&out.stderr);
        assert_eq!(out.status.code(), Some(1), "{stderr}");
        assert!(stderr.contains("port 0") && stderr.contains("1-65535"), "{stderr}");
    }
}
