//! A private bus for the opt-in D-Bus startup tests. No desktop services.
use std::io::{BufRead, BufReader};
use std::process::{Child, Command, Stdio};
use zbus::blocking::connection::Builder;

pub(crate) struct TestBus {
    daemon: Child,
    address: String,
}

impl TestBus {
    pub(crate) fn start() -> Self {
        let mut bus = Self {
            daemon: Command::new("dbus-daemon")
                .args(["--session", "--nofork", "--print-address=1"])
                .stdout(Stdio::piped())
                .spawn()
                .unwrap(),
            address: String::new(),
        };
        BufReader::new(bus.daemon.stdout.take().unwrap())
            .read_line(&mut bus.address)
            .unwrap();
        assert!(!bus.address.trim().is_empty());
        bus
    }

    pub(crate) fn connection(&self) -> Builder<'static> {
        Builder::address(self.address.trim()).unwrap()
    }
}

impl Drop for TestBus {
    fn drop(&mut self) {
        let _ = self.daemon.kill();
        let _ = self.daemon.wait();
    }
}
