//! Real PipeWire, no desktop. The companion script creates a private server.
#![cfg(all(target_os = "linux", feature = "pipewire"))]

use std::os::fd::OwnedFd;
use std::os::unix::net::UnixStream;
use std::path::Path;
use std::time::{Duration, Instant};

use freefall_linux::{pixels, portal::Stream, portal_dbus::FrameSource, pw::PipeWireFrames};

#[test]
#[ignore = "requires the private server in clients/linux/scripts/pipewire_e2e.py"]
fn private_video_stream() {
    let runtime = std::env::var_os("PIPEWIRE_RUNTIME_DIR").unwrap();
    let node = std::env::var("FREEFALL_TEST_NODE").unwrap().parse().unwrap();
    let socket = UnixStream::connect(Path::new(&runtime).join("freefall-test")).unwrap();
    let stream = Stream {
        node,
        ..Default::default()
    };
    let mut source = PipeWireFrames::start(OwnedFd::from(socket).into(), &stream).unwrap();
    let read = |frames: &PipeWireFrames| {
        let f = frames.current().expect("a frame is available when start returns");
        assert_eq!([f.width, f.height], [320, 240]);
        pixels::to_rgb(&f.data, f.width, f.height, f.stride, f.format).unwrap()
    };
    let first = read(&source);
    assert!(first.iter().any(|&v| v != 0));
    // Let the generator advance. Until refresh, the capture still owns the
    // first frame, even when the producer has already reused its buffer.
    std::thread::sleep(Duration::from_millis(250));
    assert!(read(&source) == first, "frame changed before refresh");
    let start = Instant::now();
    loop {
        source.refresh();
        if read(&source) != first {
            break;
        }
        assert!(start.elapsed() < Duration::from_secs(2), "stale video frame");
        std::thread::sleep(Duration::from_millis(30));
    }

    // The harness stops either the video source alone or the entire server.
    std::fs::write(Path::new(&runtime).join("stop-video"), []).unwrap();
    let start = Instant::now();
    loop {
        source.refresh();
        if source.current().is_none() {
            break;
        }
        assert!(
            start.elapsed() < Duration::from_secs(3),
            "last frame remained available after source shutdown"
        );
        std::thread::sleep(Duration::from_millis(30));
    }
}
