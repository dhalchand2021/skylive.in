//! Private mode and windows their app has not (fully) drawn, against a real X
//! server. When Composite redirects such a window its pixmap still holds what
//! was on the screen, another app's window on top included, so no frame may
//! show it. Toolkits repaint fast enough to hide a mistake here, so this test
//! draws its own raw windows.
//!
//! Run by `clients/linux/scripts/e2e.sh` on its Xvfb; skipped unless
//! FREEFALL_LINUX_E2E=1, and compiled only on Linux.

#![cfg(target_os = "linux")]

use std::time::{Duration, Instant};

use freefall_client_core::backend::Capture;
use freefall_client_core::privacy::{CaptureScope, ProcessProbe, TargetBinding, plan_capture};
use freefall_linux::proc::ProcProbe;
use freefall_linux::x11::{X11, X11Capture};
use x11rb::connection::Connection;
use x11rb::protocol::xproto::{
    AtomEnum, ConfigureWindowAux, ConnectionExt as _, CreateGCAux, CreateWindowAux, PropMode, Rectangle, WindowClass,
};
use x11rb::rust_connection::RustConnection;
use x11rb::wrapper::ConnectionExt as _;

const BLUE: u32 = 0x2050c0;
const RED: u32 = 0xe02020;
const SIZE: (u16, u16) = (300, 200);

/// An app's X connection. Its windows go away with it.
struct App {
    conn: RustConnection,
    root: u32,
}

impl App {
    fn connect() -> App {
        let (conn, screen) = RustConnection::connect(None).unwrap();
        let root = conn.setup().roots[screen].root;
        App { conn, root }
    }

    /// Without a background the server never fills the window itself.
    fn window(&self, parent: u32, at: (i16, i16), size: (u16, u16), background: Option<u32>) -> u32 {
        let id = self.conn.generate_id().unwrap();
        let aux = CreateWindowAux::new().background_pixel(background);
        self.conn
            .create_window(
                x11rb::COPY_DEPTH_FROM_PARENT,
                id,
                parent,
                at.0,
                at.1,
                size.0,
                size.1,
                0,
                WindowClass::INPUT_OUTPUT,
                x11rb::COPY_FROM_PARENT,
                &aux,
            )
            .unwrap();
        id
    }

    /// Make `window` one of this process's top-level windows.
    fn own(&self, window: u32) {
        let atom = self.conn.intern_atom(false, b"_NET_WM_PID").unwrap();
        let atom = atom.reply().unwrap().atom;
        self.conn
            .change_property32(
                PropMode::REPLACE,
                window,
                atom,
                AtomEnum::CARDINAL,
                &[std::process::id()],
            )
            .unwrap();
    }

    fn map(&self, window: u32) {
        self.conn.map_window(window).unwrap();
        self.conn.sync().unwrap();
    }

    fn fill(&self, window: u32, r: (i16, i16, u16, u16)) {
        let gc = self.conn.generate_id().unwrap();
        self.conn
            .create_gc(gc, window, &CreateGCAux::new().foreground(BLUE))
            .unwrap();
        let r = Rectangle {
            x: r.0,
            y: r.1,
            width: r.2,
            height: r.3,
        };
        self.conn.poly_fill_rectangle(window, gc, &[r]).unwrap();
        self.conn.sync().unwrap();
    }
}

fn me() -> TargetBinding {
    let pid = std::process::id();
    TargetBinding {
        pid,
        start_time: ProcProbe.start_time(pid).unwrap(),
    }
}

fn shown(cap: &X11Capture) -> bool {
    cap.windows().iter().any(|w| w.owner == me() && w.on_screen)
}

/// Red (the other app's) and blue (the target's) pixels of a Private frame.
fn pixels(cap: &mut X11Capture) -> (usize, usize) {
    let scope = CaptureScope::Private {
        display: 1,
        binding: me(),
        name: "raw".into(),
    };
    let plan = plan_capture(&scope, cap.display_bounds(1).unwrap(), &cap.windows()).unwrap();
    let (canvas, _) = cap.grab_canvas(1, &plan).unwrap();
    let count = |is: fn(&[u8]) -> bool| canvas.rgb.chunks(3).filter(|p| is(p)).count();
    (count(|p| p[0] > 150 && p[1] < 100), count(|p| p[2] > 150 && p[0] < 100))
}

fn assert_never_shown(cap: &mut X11Capture, what: &str) {
    for _ in 0..5 {
        if shown(cap) {
            let (red, _) = pixels(cap);
            panic!("{what}: the window is shown, with {red} pixels of the other app");
        }
        std::thread::sleep(Duration::from_millis(50));
    }
}

fn wait_until_shown(cap: &X11Capture) {
    let deadline = Instant::now() + Duration::from_secs(5);
    while !shown(cap) {
        assert!(Instant::now() < deadline, "timed out waiting for the drawn window");
        std::thread::sleep(Duration::from_millis(50));
    }
}

/// The target at (600, 400) and another app's red window over its middle.
fn scene(background: Option<u32>, child: bool) -> (App, App, u32, Option<u32>) {
    let (app, other) = (App::connect(), App::connect());
    let top = app.window(app.root, (600, 400), SIZE, background);
    app.own(top);
    let child = child.then(|| {
        let c = app.window(top, (50, 50), (200, 100), None);
        app.map(c);
        c
    });
    app.map(top);
    let red = other.window(other.root, (690, 460), (120, 80), Some(RED));
    other.map(red);
    (app, other, top, child)
}

fn capture() -> X11Capture {
    X11Capture::new(X11::connect().unwrap(), Some(me())).unwrap()
}

// One test: every scene belongs to this process, so they run one at a time.
#[test]
fn a_window_not_fully_drawn_is_never_in_a_private_frame() {
    if std::env::var("FREEFALL_LINUX_E2E").as_deref() != Ok("1") {
        eprintln!("skipped: run clients/linux/scripts/e2e.sh (sets FREEFALL_LINUX_E2E=1)");
        return;
    }
    let (w, h) = SIZE;
    let whole = w as usize * h as usize;

    // The app draws nothing, then two corners, then everything.
    let (app, other, top, _) = scene(None, false);
    let mut cap = capture();
    assert_never_shown(&mut cap, "nothing drawn");
    app.fill(top, (0, 0, 20, 20));
    app.fill(top, (w as i16 - 20, h as i16 - 20, 20, 20));
    assert_never_shown(&mut cap, "two corners drawn");
    app.fill(top, (0, 0, w, h));
    wait_until_shown(&cap);
    assert_eq!(pixels(&mut cap), (0, whole), "only the target's own pixels");

    // A resize makes a new pixmap, seeded from the screen again.
    let bigger = ConfigureWindowAux::new().width(w as u32 + 40).height(h as u32 + 40);
    app.conn.configure_window(top, &bigger).unwrap();
    app.conn.sync().unwrap();
    assert_never_shown(&mut cap, "resized and not redrawn");
    app.fill(top, (0, 0, w + 40, h + 40));
    wait_until_shown(&cap);
    assert_eq!(pixels(&mut cap).0, 0);
    drop((cap, app, other));

    // The window is drawn, a child window inside it is not.
    let (app, _other, _, child) = scene(Some(BLUE), true);
    let mut cap = capture();
    assert_never_shown(&mut cap, "child not drawn");
    app.fill(child.unwrap(), (0, 0, 200, 100));
    wait_until_shown(&cap);
    assert_eq!(pixels(&mut cap), (0, whole));
}
