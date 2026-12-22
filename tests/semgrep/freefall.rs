//! Cases for the Rust rules of .semgrep/freefall.yml, read by `semgrep --test`.
//!
//! Never compiled and never run: no crate lists this file. The comment above
//! each line names the rule that must report it (ruleid) or must leave it
//! alone (ok).

use std::net::TcpStream;

// ---------------------------------------------------------------- 6a. OS input outside the backends
fn os_input(conn: &Conn, inputs: &[INPUT], h: HWND, pattern: &IUIAutomationInvokePattern, s: &Session) {
    // ruleid: freefall-client-os-input
    unsafe { SendInput(inputs, size_of::<INPUT>() as i32) };
    // ruleid: freefall-client-os-input
    unsafe { PostMessageW(Some(h), WM_KEYDOWN, WPARAM(13), LPARAM(0)) }.ok();
    // ruleid: freefall-client-os-input
    unsafe { SetCursorPos(10, 20) }.ok();
    // ruleid: freefall-client-os-input
    conn.xtest_fake_input(KEY_PRESS_EVENT, 36, 0, root, 0, 0, 0).ok();
    // ruleid: freefall-client-os-input
    unsafe { pattern.Invoke() }.ok();
    // ruleid: freefall-client-os-input
    s.notify("NotifyKeyboardKeysym", &(&handle, Options::new(), 0xff0d, 1u32)).ok();
    // ruleid: freefall-client-os-input
    let pressed: bool = bus.call(&o.bus, &o.path, ACTION, "DoAction", &(0,)).unwrap();
    // ruleid: freefall-client-os-input
    let mut keyboard = enigo::Enigo::new(&enigo::Settings::default()).unwrap();
    // ok: freefall-client-os-input
    let role: u32 = bus.call(&o.bus, &o.path, ACCESSIBLE, "GetRole", &()).unwrap();
    // ok: freefall-client-os-input
    let button = keysyms::evdev_button(1);
    // ok: freefall-client-os-input
    let state = unsafe { GetAsyncKeyState(27) };
    // ok: freefall-client-os-input
    input.post(&events, Mode::Drive, None).ok();
}

// ---------------------------------------------------------------- 6b. a new socket
fn network(addr: &SocketAddr, url: &str) {
    // ruleid: freefall-client-network
    let stream = TcpStream::connect(addr).unwrap();
    // ruleid: freefall-client-network
    let probe = std::net::TcpStream::connect_timeout(addr, Duration::from_millis(300));
    // ruleid: freefall-client-network
    let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    // ruleid: freefall-client-network
    let udp = UdpSocket::bind("0.0.0.0:0").unwrap();
    // ruleid: freefall-client-network
    let (ws, _) = tungstenite::connect(url).unwrap();
    // ruleid: freefall-client-network
    let body = reqwest::blocking::get(url).unwrap();
    // ruleid: freefall-client-network
    let page = ureq::get(url).call().unwrap();
    // ok: freefall-client-network
    let parsed: SocketAddr = "127.0.0.1:8765".parse().unwrap();
    // ok: freefall-client-network
    session.send(&Message::Text(text)).ok();
}

// ---------------------------------------------------------------- 6c. a new process
fn process(line: &str) {
    // ruleid: freefall-client-process
    let child = Command::new("sh").arg("-c").arg(line).spawn();
    // ruleid: freefall-client-process
    let status = std::process::Command::new("open").arg(line).status();
    // ruleid: freefall-client-process
    unsafe { ShellExecuteW(None, w!("open"), &HSTRING::from(line), None, None, SW_SHOW) };
    // ruleid: freefall-client-process
    unsafe { CreateProcessW(None, Some(cmdline), None, None, false, flags, None, None, &si, &mut pi) }.ok();
    // ok: freefall-client-process
    let cmd = Command::new(kind, args, line, index);
    // ok: freefall-client-process
    let me = std::process::id();
    // ok: freefall-client-process
    std::process::exit(2);
}

#[cfg(test)]
mod tests {
    #[test]
    fn a_unit_test_may_start_a_child() {
        // ok: freefall-client-process
        let mut child = std::process::Command::new("cmd").args(["/C", "exit 0"]).spawn().unwrap();
        child.wait().unwrap();
    }
}
