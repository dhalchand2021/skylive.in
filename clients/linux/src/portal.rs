//! xdg-desktop-portal rules for Wayland, pure so they are tested on any OS.
//! The D-Bus calls are in `portal_dbus` (Linux only).
//!
//! - ScreenCast: full screen is a monitor source; Private mode a window
//!   source, so the compositor streams that one window and nothing else.
//!   The user picks the source in the compositor's dialog.
//! - Private mode does not trust that pick. Wayland names no pid for a
//!   window stream, and the user can pick any app's window. Before the dialog
//!   opens the client names the target ([`pick_notice`]); a [`WindowCheck`]
//!   must pass on the first frame before it is used, and again every
//!   [`RECHECK_EVERY`] and whenever the frame size changes. The first failed
//!   check stops the stream for good ([`PrivateStream`]). Where no check is
//!   possible, Private mode is refused ([`NO_WINDOW_CHECK`]).
//! - RemoteDesktop (drive mode): keyboard and pointer, in the same session
//!   as the screencast so absolute pointer positions map to the stream.
//! - GlobalShortcuts: the stop shortcut (see `monitor`).

use std::sync::{Mutex, mpsc};
use std::time::{Duration, Instant};

use freefall_client_core::privacy::{TargetBinding, WindowInfo};

pub const DESTINATION: &str = "org.freedesktop.portal.Desktop";
pub const OBJECT: &str = "/org/freedesktop/portal/desktop";

/// ScreenCast source types.
pub const SOURCE_MONITOR: u32 = 1;
pub const SOURCE_WINDOW: u32 = 2;
/// RemoteDesktop device types.
pub const DEVICE_KEYBOARD: u32 = 1;
pub const DEVICE_POINTER: u32 = 2;
/// ScreenCast cursor mode: drawn into the frames (so the model sees it).
pub const CURSOR_EMBEDDED: u32 = 2;
/// How long a started stream may take to deliver its first frame.
pub const FIRST_FRAME_TIMEOUT: Duration = Duration::from_secs(5);

pub fn source_type(private: bool) -> u32 {
    if private { SOURCE_WINDOW } else { SOURCE_MONITOR }
}

/// The Request object a portal call will answer on: the sender's unique
/// name without ':' and with '.' as '_', then the handle token.
pub fn request_path(unique_name: &str, token: &str) -> String {
    let sender = unique_name.trim_start_matches(':').replace('.', "_");
    format!("{OBJECT}/request/{sender}/{token}")
}

/// Request.Response codes.
pub fn response(code: u32) -> Result<(), String> {
    match code {
        0 => Ok(()),
        1 => Err("the user cancelled the portal dialog".into()),
        _ => Err("the portal request failed".into()),
    }
}

/// The `[x, y, w, h]` of a `w` x `h` frame that holds the picture: the
/// producer's video crop when it is a valid one inside the frame, else the
/// whole frame. GNOME streams a window inside a larger buffer (the size of
/// the monitor) and marks the window with a crop; without it the window is a
/// small picture in a corner of a black frame.
pub fn crop_region(w: u32, h: u32, crop: Option<[i32; 4]>) -> [u32; 4] {
    let full = [0, 0, w, h];
    let Some(c) = crop else { return full };
    let [Ok(x), Ok(y), Ok(cw), Ok(ch)] = c.map(u32::try_from) else {
        return full;
    };
    let inside = |start: u32, len: u32, max: u32| start.checked_add(len).is_some_and(|end| end <= max);
    if cw == 0 || ch == 0 || !inside(x, cw, w) || !inside(y, ch, h) {
        return full;
    }
    [x, y, cw, ch]
}

/// Pixels per logical point of a stream whose frames come from buffers of
/// `buffer` pixels, against the stream's logical `size`: their ratio when it
/// is one scale for both sides from 1 to 4 (HiDPI), else 1. GNOME's size is
/// that of the monitor-sized buffer a window is cut from, so the ratio holds
/// for the cropped window too; a size that does not fit the buffer (a stale
/// or decoration-less size) gives frames in points.
pub fn stream_scale(size: Option<[i32; 2]>, buffer: [u32; 2]) -> f64 {
    let Some([w, h]) = size else { return 1.0 };
    if w <= 0 || h <= 0 {
        return 1.0;
    }
    let k = f64::from(buffer[0]) / f64::from(w);
    // Rounding slack, in pixels, on the other side.
    let uniform = (f64::from(buffer[1]) - f64::from(h) * k).abs() <= 2.0;
    if uniform && (1.0..=4.0).contains(&k) { k } else { 1.0 }
}

/// One PipeWire stream the portal started.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct Stream {
    pub node: u32,
    /// Position in the compositor's logical space (monitor sources).
    pub position: Option<[i32; 2]>,
    pub size: Option<[i32; 2]>,
    pub source_type: Option<u32>,
    /// `pipewire-serial` (ScreenCast v6). Unlike `node`, which can name
    /// another node in the client's own PipeWire connection, a serial is
    /// never reused. Older portals send none.
    pub serial: Option<u64>,
}

impl Stream {
    /// `[x, y, w, h]` in logical points, from the stream properties (or the
    /// frame size when the compositor omits the size or reports an empty one).
    pub fn bounds(&self, frame: Option<[u32; 2]>) -> Option<[f64; 4]> {
        let [x, y] = self.position.unwrap_or([0, 0]);
        let [w, h] = match self.size {
            Some([w, h]) if w > 0 && h > 0 => [f64::from(w), f64::from(h)],
            _ => frame?.map(f64::from),
        };
        (w > 0.0 && h > 0.0).then_some([x as f64, y as f64, w, h])
    }
}

/// The window list a Wayland session can offer: in Private mode the one
/// window the user picked for the target, filling the stream. Wayland does
/// not say which process owns that window, so the caller lists it only while
/// the stream's [`PrivateStream`] is trusted.
pub fn private_window(stream: &Stream, target: TargetBinding, frame: Option<[u32; 2]>) -> Vec<WindowInfo> {
    match (stream.source_type, stream.bounds(frame)) {
        (Some(SOURCE_WINDOW), Some(b)) => vec![WindowInfo {
            owner: target,
            rect: [0.0, 0.0, b[2], b[3]],
            on_screen: true,
        }],
        _ => Vec::new(),
    }
}

/// A node the portal's PipeWire remote lists: its global id and the
/// `object.serial` it carries, if any.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct RemoteNode {
    pub id: u32,
    pub serial: Option<u64>,
}

/// What the capture stream links to (`target.object`).
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Link {
    /// A node serial: the portal's own (ScreenCast v6), or the one the
    /// remote lists for the node id that same portal session returned.
    Serial(u64),
    /// The portal session's node id, listed by the remote without a serial.
    Node(u32),
}

/// Picks the one node the capture may link to, from the portal session's
/// stream and the nodes its PipeWire remote lists. Never guesses: the
/// stream's serial, else its node id, must be listed, or this refuses
/// (public #1185, #1222).
pub fn link_target(stream: &Stream, remote: &[RemoteNode]) -> Result<Link, String> {
    if let Some(serial) = stream.serial {
        return match remote.iter().any(|n| n.serial == Some(serial)) {
            true => Ok(Link::Serial(serial)),
            false => Err(format!(
                "pipewire: the portal's stream (serial {serial}) is not in its PipeWire remote; \
                 refusing to capture, so no other camera or screen is linked"
            )),
        };
    }
    match remote.iter().find(|n| n.id == stream.node) {
        Some(RemoteNode { serial: Some(s), .. }) => Ok(Link::Serial(*s)),
        Some(n) => Ok(Link::Node(n.id)),
        None => Err(format!(
            "pipewire: the portal gave no stream serial (ScreenCast older than v6) and its node {} \
             is not in its PipeWire remote; refusing to capture, so no other camera or screen is linked",
            stream.node
        )),
    }
}

/// Stores the newest frame; the first one also says the stream is ready.
/// The portal starts the stream before the compositor has drawn into it,
/// and until then there is nothing to send and (KDE window streams) no
/// size, so readiness waits for a frame (public #801, #398).
pub fn publish_frame<T>(latest: &Mutex<Option<T>>, frame: T, ready: &mpsc::Sender<Result<(), String>>) {
    let Ok(mut slot) = latest.lock() else { return };
    if slot.replace(frame).is_none() {
        let _ = ready.send(Ok(()));
    }
}

/// The error for a capture stream PipeWire put in its error state, sent at
/// once so the client stops instead of waiting out `FIRST_FRAME_TIMEOUT`.
/// "no more input formats" means the compositor and the client found no
/// video format in common (public #1495: niri requires a DMA-BUF modifier,
/// and Freefall can only read linear ones).
pub fn stream_failed(error: &str) -> String {
    if error.contains("no more input formats") {
        format!(
            "pipewire: the compositor offers no video format Freefall can read ({error}): it shares \
             only shared-memory or linear DMA-BUF frames in 32-bit RGB, and this compositor or GPU \
             offered neither; capture stopped"
        )
    } else {
        format!("pipewire: the capture stream failed ({error}); capture stopped")
    }
}

/// Waits for `publish_frame`'s first signal, a setup error from the
/// PipeWire thread, or `timeout`.
pub fn wait_for_first_frame(ready: &mpsc::Receiver<Result<(), String>>, timeout: Duration) -> Result<(), String> {
    match ready.recv_timeout(timeout) {
        Ok(result) => result,
        Err(mpsc::RecvTimeoutError::Timeout) => Err(format!(
            "pipewire: timed out waiting for the first frame: no frame from the compositor in {} s",
            timeout.as_secs()
        )),
        Err(mpsc::RecvTimeoutError::Disconnected) => Err("pipewire thread ended".into()),
    }
}

/// How often a Private-mode stream is checked again while it runs.
pub const RECHECK_EVERY: Duration = Duration::from_secs(5);
/// Rounding slack, in points, between a frame and a window size.
pub const SIZE_SLACK: i32 = 2;
/// Largest width and height a server-side decoration may add to a window
/// stream: KWin streams a window with its title bar (a 320 x 200 GTK window
/// streams as 320 x 228), which the app's AT-SPI extents leave out.
pub const MAX_DECORATION: [i32; 2] = [16, 48];

/// Why Private mode does not start where no [`WindowCheck`] is possible.
pub const NO_WINDOW_CHECK: &str = "Private mode is not available on this Wayland desktop: \
     Freefall cannot check that the window picked in the screen-sharing dialog belongs to the target";

/// Shown before the Private-mode dialog opens.
pub fn pick_notice(name: &str) -> String {
    format!("Pick the window of {name} in the screen-sharing dialog")
}

/// Proves that a Private-mode stream shows the target's window, given the
/// size in logical points of its latest frame: Ok, or Err with a plain reason.
///
/// The AT-SPI check matches sizes ([`check_window_size`]): it catches a wrong
/// pick of a window of another size, and refuses a size that another app's
/// window or a monitor shares; it cannot catch a window of exactly the
/// target's size that AT-SPI does not see.
/// A compositor that names a window's pid is stronger: on Hyprland the IPC
/// client list (PR #207) gives each window its pid and size, and a check for
/// a window of the target's pid with the frame's size fits this same slot.
pub type WindowCheck = Box<dyn FnMut([u32; 2]) -> Result<(), String>>;

/// Whether a frame of `frame` points can show a window of `window` points:
/// the same size within [`SIZE_SLACK`], or larger by at most a server-side
/// decoration ([`MAX_DECORATION`]).
pub fn window_matches(frame: [u32; 2], window: [i32; 2]) -> bool {
    let d = |i: usize| i64::from(frame[i]) - i64::from(window[i]);
    let fits = |i: usize| (-i64::from(SIZE_SLACK)..=i64::from(MAX_DECORATION[i] + SIZE_SLACK)).contains(&d(i));
    fits(0) && fits(1)
}

/// Largest width and height a desktop's panels and docks may take from a
/// monitor: a window within this of a monitor's size fills its work area
/// (maximised) or the whole monitor (full screen).
pub const MAX_PANELS: i32 = 128;

/// What a [`check_window_size`] compares a frame with, in logical points.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Desktop {
    /// The target's window sizes (`atspi::window_sizes`).
    pub target: Vec<[i32; 2]>,
    /// The showing top-level windows of every other app AT-SPI sees, by app
    /// name (`atspi::other_windows`).
    pub others: Vec<(String, [i32; 2])>,
    /// The monitors' sizes.
    pub monitors: Vec<[i32; 2]>,
}

/// A monitor's size in logical points from its current mode in pixels,
/// its scale and its transform (Mutter's numbering: odd turns it on its
/// side). A physical layout keeps pixels.
pub fn logical_size(mode: [i32; 2], scale: f64, transform: u32, physical_layout: bool) -> [i32; 2] {
    let [w, h] = if transform % 2 == 1 { [mode[1], mode[0]] } else { mode };
    if physical_layout || scale <= 0.0 {
        return [w, h];
    }
    [
        (f64::from(w) / scale).round() as i32,
        (f64::from(h) / scale).round() as i32,
    ]
}

/// Whether a frame of `frame` points fills a monitor of `monitor` points:
/// its full size (a decoration allowed), or its work area with panels and
/// docks of at most [`MAX_PANELS`] taken off.
pub fn fills_monitor(frame: [u32; 2], monitor: [i32; 2]) -> bool {
    let d = |i: usize| i64::from(monitor[i]) - i64::from(frame[i]);
    let fits = |i: usize| (-i64::from(MAX_DECORATION[i] + SIZE_SLACK)..=i64::from(MAX_PANELS)).contains(&d(i));
    fits(0) && fits(1)
}

/// Ok when a frame of `frame` points can only be one of the target's
/// windows: it matches one of them ([`window_matches`]), and no other app's
/// window and no monitor has a size it also matches. Windows of the same
/// size (maximised or full screen, split siblings on a tiling compositor)
/// cannot be told apart by size, so such a match is refused.
pub fn check_window_size(name: &str, frame: [u32; 2], desktop: &Desktop) -> Result<(), String> {
    let [w, h] = frame;
    if desktop.target.is_empty() {
        return Err(format!(
            "{name} shows no window that accessibility (AT-SPI) can see (minimised or closed?), \
             so the picked window cannot be checked"
        ));
    }
    if !desktop.target.iter().any(|s| window_matches(frame, *s)) {
        let seen: Vec<String> = desktop.target.iter().map(|s| format!("{} x {}", s[0], s[1])).collect();
        return Err(format!(
            "the picked window ({w} x {h}) is not a window of {name} (its windows: {}); pick the window of {name}",
            seen.join(", ")
        ));
    }
    if let Some(m) = desktop.monitors.iter().find(|m| fills_monitor(frame, **m)) {
        return Err(format!(
            "the picked window ({w} x {h}) fills a monitor ({} x {}), and so may any other app's window, \
             so Freefall cannot tell it is a window of {name}; un-maximise {name} (or leave full screen) \
             and give it a size of its own",
            m[0], m[1]
        ));
    }
    let mut same: Vec<&str> = desktop
        .others
        .iter()
        .filter(|(_, s)| window_matches(frame, *s))
        .map(|(app, _)| if app.is_empty() { "an unnamed app" } else { app.as_str() })
        .collect();
    if !same.is_empty() {
        same.sort_unstable();
        same.dedup();
        return Err(format!(
            "the picked window ({w} x {h}) has the same size as other windows ({}), \
             so Freefall cannot tell it is a window of {name}; un-maximise or resize {name} \
             so its size is its own",
            same.join(", ")
        ));
    }
    Ok(())
}

/// A Private-mode stream and the check it must keep passing. The first
/// failure latches: no frame is used after it, and the window list is empty.
pub struct PrivateStream {
    pub target: TargetBinding,
    check: WindowCheck,
    /// Frame size and time of the last check that passed.
    checked: Option<([u32; 2], Instant)>,
    /// Set by the first failed check.
    failed: Option<String>,
    /// A check passed before, so frames may have been sent.
    passed: bool,
}

impl PrivateStream {
    pub fn new(target: TargetBinding, check: WindowCheck) -> Self {
        PrivateStream {
            target,
            check,
            checked: None,
            failed: None,
            passed: false,
        }
    }

    /// Check a frame of `frame` points when it is the first, its size
    /// changed, or [`RECHECK_EVERY`] passed since the last pass.
    pub fn verify(&mut self, frame: [u32; 2]) -> Result<(), String> {
        if let Some(why) = &self.failed {
            return Err(why.clone());
        }
        if let Some((size, at)) = self.checked
            && size == frame
            && at.elapsed() < RECHECK_EVERY
        {
            return Ok(());
        }
        match (self.check)(frame) {
            Ok(()) => {
                self.checked = Some((frame, Instant::now()));
                self.passed = true;
                Ok(())
            }
            Err(e) => {
                // Earlier frames may have gone: only the next ones are held back.
                let sent = if self.passed {
                    "no further frames will be sent"
                } else {
                    "no frame was sent"
                };
                let why = format!(
                    "Private mode stopped, {sent}: {e}. The stop holds for the rest of this run, \
                     even if the window changes back; restart the run to pick a window again"
                );
                self.failed = Some(why.clone());
                self.checked = None;
                Err(why)
            }
        }
    }

    /// A check passed and none failed.
    pub fn trusted(&self) -> bool {
        self.failed.is_none() && self.checked.is_some()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn node(id: u32, serial: Option<u64>) -> RemoteNode {
        RemoteNode { id, serial }
    }

    #[test]
    fn a_portal_serial_is_linked_by_serial_even_when_its_node_id_names_another_node() {
        // The portal said node 42, serial 900; in this connection id 42 is
        // a camera (serial 7). The link goes to serial 900 only.
        let stream = Stream {
            node: 42,
            serial: Some(900),
            ..Stream::default()
        };
        let remote = [node(42, Some(7)), node(57, Some(900))];
        assert_eq!(link_target(&stream, &remote), Ok(Link::Serial(900)));
    }

    #[test]
    fn a_portal_serial_the_remote_does_not_list_is_refused() {
        let stream = Stream {
            node: 42,
            serial: Some(900),
            ..Stream::default()
        };
        // Same id, other serial: still refused, never matched by id.
        let err = link_target(&stream, &[node(42, Some(7))]).unwrap_err();
        assert!(err.contains("serial 900") && err.contains("refusing"), "{err}");
        assert!(link_target(&stream, &[]).is_err());
    }

    #[test]
    fn without_a_serial_only_the_sessions_own_node_id_is_linked() {
        let stream = Stream {
            node: 42,
            ..Stream::default()
        };
        // The remote's serial for that id pins the link to that node.
        assert_eq!(
            link_target(&stream, &[node(7, Some(1)), node(42, Some(900))]),
            Ok(Link::Serial(900))
        );
        // A remote with no serials: the id itself.
        assert_eq!(
            link_target(&stream, &[node(7, None), node(42, None)]),
            Ok(Link::Node(42))
        );
    }

    #[test]
    fn without_a_serial_an_unlisted_node_id_is_refused() {
        let stream = Stream {
            node: 42,
            ..Stream::default()
        };
        // Another node is listed (a camera, say); it is never picked.
        for remote in [vec![node(7, Some(1))], vec![node(43, None)], Vec::new()] {
            let err = link_target(&stream, &remote).unwrap_err();
            assert!(
                err.contains("no stream serial") && err.contains("node 42") && err.contains("refusing"),
                "{err}"
            );
        }
    }

    #[test]
    fn only_use_frame_dimensions_when_portal_size_is_unavailable() {
        let mut stream = Stream {
            position: Some([-800, 10]),
            ..Stream::default()
        };
        let frame = Some([1600, 1200]);
        for size in [None, Some([0, 0]), Some([800, 0]), Some([-1, 600])] {
            stream.size = size;
            assert_eq!(stream.bounds(None), None);
            assert_eq!(stream.bounds(Some([0, 600])), None);
            assert_eq!(stream.bounds(frame), Some([-800.0, 10.0, 1600.0, 1200.0]));
        }

        // Keep logical dimensions on a scaled display.
        stream.size = Some([800, 600]);
        assert_eq!(stream.bounds(frame), Some([-800.0, 10.0, 800.0, 600.0]));
    }

    #[test]
    fn first_frame_supplies_missing_portal_bounds_before_ready() {
        let stream = Stream::default();
        let latest: Mutex<Option<[u32; 2]>> = Mutex::new(None);
        let (tx, rx) = mpsc::channel();
        let bounds = || stream.bounds(*latest.lock().unwrap());
        assert_eq!(bounds(), None);
        assert!(
            wait_for_first_frame(&rx, Duration::ZERO)
                .unwrap_err()
                .contains("timed out")
        );

        publish_frame(&latest, [2, 1], &tx);
        wait_for_first_frame(&rx, Duration::ZERO).unwrap();
        assert_eq!(bounds(), Some([0.0, 0.0, 2.0, 1.0]));

        // Later frames replace the newest one and never signal again.
        publish_frame(&latest, [3, 1], &tx);
        assert_eq!(bounds(), Some([0.0, 0.0, 3.0, 1.0]));
        assert_eq!(rx.try_recv(), Err(mpsc::TryRecvError::Empty));
    }

    #[test]
    fn startup_preserves_setup_errors_and_detects_worker_exit() {
        let (tx, rx) = mpsc::channel();
        tx.send(Err("pipewire: setup failed".into())).unwrap();
        drop(tx);
        assert_eq!(
            wait_for_first_frame(&rx, Duration::ZERO).unwrap_err(),
            "pipewire: setup failed"
        );
        assert_eq!(
            wait_for_first_frame(&rx, Duration::ZERO).unwrap_err(),
            "pipewire thread ended"
        );
    }

    #[test]
    fn a_failed_format_negotiation_stops_at_once_with_a_clear_error() {
        // public #1495: the link fails with "no more input formats"; the
        // stream's error state is sent on the ready channel and ends the
        // wait right away, not after FIRST_FRAME_TIMEOUT.
        let (tx, rx) = mpsc::channel();
        let worker = std::thread::spawn(move || {
            std::thread::sleep(Duration::from_millis(20));
            let _ = tx.send(Err(stream_failed("no more input formats")));
        });
        let start = std::time::Instant::now();
        let err = wait_for_first_frame(&rx, FIRST_FRAME_TIMEOUT).unwrap_err();
        worker.join().unwrap();
        assert!(start.elapsed() < Duration::from_secs(2), "{:?}", start.elapsed());
        assert!(!err.contains("timed out"), "{err}");
        assert!(err.contains("no video format Freefall can read"), "{err}");
        assert!(err.contains("no more input formats"), "{err}");
        assert!(err.contains("capture stopped"), "{err}");
    }

    #[test]
    fn other_stream_errors_keep_pipewires_message() {
        let err = stream_failed("error alloc buffers: Invalid argument");
        assert_eq!(
            err,
            "pipewire: the capture stream failed (error alloc buffers: Invalid argument); capture stopped"
        );
    }

    #[test]
    fn first_frame_wait_times_out_with_a_clear_error() {
        let (_tx, rx) = mpsc::channel::<Result<(), String>>();
        let start = std::time::Instant::now();
        let err = wait_for_first_frame(&rx, Duration::from_millis(50)).unwrap_err();
        assert!(start.elapsed() >= Duration::from_millis(50));
        assert!(err.contains("no frame from the compositor"), "{err}");
    }

    /// KDE Plasma on Wayland: a window stream's portal properties carry no
    /// size (or 0 x 0). Private mode has no window until the first frame,
    /// and then the window fills the frame. A frame that arrives on the
    /// PipeWire thread reaches the capture side through the shared slot.
    #[test]
    fn kde_window_stream_without_a_size_gets_its_window_from_the_first_frame() {
        let t = TargetBinding { pid: 7, start_time: 8 };
        for size in [None, Some([0, 0])] {
            let kde = Stream {
                node: 52,
                position: None,
                size,
                source_type: Some(SOURCE_WINDOW),
                serial: None,
            };
            let latest = std::sync::Arc::new(Mutex::new(None::<[u32; 2]>));
            let (tx, rx) = mpsc::channel();
            assert!(private_window(&kde, t, *latest.lock().unwrap()).is_empty());

            let shared = latest.clone();
            let worker = std::thread::spawn(move || {
                std::thread::sleep(Duration::from_millis(20));
                publish_frame(&shared, [750, 444], &tx);
            });
            wait_for_first_frame(&rx, FIRST_FRAME_TIMEOUT).unwrap();
            worker.join().unwrap();
            assert_eq!(
                private_window(&kde, t, *latest.lock().unwrap()),
                vec![WindowInfo {
                    owner: t,
                    rect: [0.0, 0.0, 750.0, 444.0],
                    on_screen: true
                }]
            );
        }
    }

    #[test]
    fn scales_hidpi_streams() {
        assert_eq!(stream_scale(Some([400, 300]), [800, 600]), 2.0);
        assert_eq!(stream_scale(Some([1280, 800]), [1600, 1000]), 1.25);
        assert_eq!(stream_scale(Some([1280, 800]), [1280, 800]), 1.0);
        // No size, an empty one, or one that does not fit the buffer: points.
        assert_eq!(stream_scale(None, [800, 600]), 1.0);
        assert_eq!(stream_scale(Some([0, 300]), [800, 600]), 1.0);
        assert_eq!(stream_scale(Some([320, 200]), [320, 228]), 1.0);
        assert_eq!(stream_scale(Some([1280, 800]), [320, 237]), 1.0);
    }

    #[test]
    fn crops_to_the_producers_region() {
        assert_eq!(crop_region(1280, 800, Some([26, 23, 320, 237])), [26, 23, 320, 237]);
        assert_eq!(crop_region(1280, 800, None), [0, 0, 1280, 800]);
        // Outside the frame, empty or negative: the whole frame.
        assert_eq!(crop_region(1280, 800, Some([1000, 0, 320, 237])), [0, 0, 1280, 800]);
        assert_eq!(crop_region(1280, 800, Some([0, 0, 0, 10])), [0, 0, 1280, 800]);
        assert_eq!(crop_region(1280, 800, Some([-1, 0, 10, 10])), [0, 0, 1280, 800]);
        assert_eq!(crop_region(1280, 800, Some([0, 0, 1280, 800])), [0, 0, 1280, 800]);
    }

    #[test]
    fn paths_codes_and_streams() {
        assert_eq!(
            request_path(":1.42", "ff_1"),
            "/org/freedesktop/portal/desktop/request/1_42/ff_1"
        );
        assert!(response(0).is_ok());
        assert!(response(1).unwrap_err().contains("cancelled"));
        assert!(response(2).is_err());
        assert_eq!(source_type(true), SOURCE_WINDOW);
        let monitor = Stream {
            node: 40,
            position: Some([1920, 0]),
            size: Some([2560, 1440]),
            source_type: Some(SOURCE_MONITOR),
            serial: None,
        };
        assert_eq!(monitor.bounds(None), Some([1920.0, 0.0, 2560.0, 1440.0]));
        let t = TargetBinding { pid: 5, start_time: 6 };
        assert!(
            private_window(&monitor, t, None).is_empty(),
            "a monitor stream is never a Private-mode window"
        );
        let window = Stream {
            node: 41,
            position: None,
            size: None,
            source_type: Some(SOURCE_WINDOW),
            serial: None,
        };
        assert_eq!(window.bounds(None), None);
        let empty = Stream {
            size: Some([0, 0]),
            ..window.clone()
        };
        assert_eq!(empty.bounds(None), None, "a 0 x 0 size is no size");
        assert_eq!(empty.bounds(Some([800, 600])), Some([0.0, 0.0, 800.0, 600.0]));
        let w = private_window(&window, t, Some([800, 600]));
        assert_eq!(
            w,
            vec![WindowInfo {
                owner: t,
                rect: [0.0, 0.0, 800.0, 600.0],
                on_screen: true
            }]
        );
    }

    #[test]
    fn matches_window_streams_with_target_windows() {
        let only = |target: &[[i32; 2]]| Desktop {
            target: target.to_vec(),
            monitors: vec![[1280, 800]],
            ..Desktop::default()
        };
        // GTK on GNOME: the window's extents count its shadow; the crop
        // streams about the children's union.
        let gtk = only(&[[372, 289], [320, 237]]);
        assert!(check_window_size("Mail", [320, 237], &gtk).is_ok());
        assert!(check_window_size("Mail", [372, 289], &gtk).is_ok());
        // KDE: KWin's title bar on top of a 320 x 200 window.
        assert!(check_window_size("Mail", [320, 228], &only(&[[320, 200]])).is_ok());
        // A wrong pick: a full-screen window, or one a bit smaller.
        let e = check_window_size("Mail", [1280, 800], &gtk).unwrap_err();
        assert!(
            e.contains("1280 x 800") && e.contains("not a window of Mail") && e.contains("320 x 237"),
            "{e}"
        );
        assert!(check_window_size("Mail", [300, 237], &gtk).is_err());
        assert!(check_window_size("Mail", [320, 260], &only(&[[320, 200]])).is_err());
        // No window to check against (minimised, closed): refused.
        assert!(
            check_window_size("Mail", [320, 200], &only(&[]))
                .unwrap_err()
                .contains("no window")
        );
        assert!(window_matches([321, 199], [320, 200]));
        assert!(window_matches([336, 248], [320, 200]));
        assert!(!window_matches([310, 200], [320, 200]));
        assert!(!window_matches([339, 200], [320, 200]));
        assert!(!window_matches([0, 0], [i32::MAX, i32::MAX]));
        assert!(pick_notice("Mail").contains("Pick the window of Mail"));
    }

    #[test]
    fn refuses_sizes_other_windows_or_monitors_share() {
        // A split sibling on Sway of the target's size: refused, named.
        let split = Desktop {
            target: vec![[638, 766]],
            others: vec![("KeePassXC".into(), [638, 766]), ("Files".into(), [400, 300])],
            monitors: vec![[1280, 800]],
        };
        let e = check_window_size("Mail", [638, 766], &split).unwrap_err();
        assert!(
            e.contains("(638 x 766) has the same size as other windows (KeePassXC)")
                && e.contains("cannot tell it is a window of Mail")
                && e.contains("un-maximise or resize Mail")
                && !e.contains("Files"),
            "{e}"
        );
        // Only sizes that match count: a sibling of another size is fine.
        let unique = Desktop {
            others: vec![("Files".into(), [400, 300])],
            ..split.clone()
        };
        assert!(check_window_size("Mail", [638, 766], &unique).is_ok());
        // Maximised (the work area under a 32-point bar) or full screen:
        // refused even when no other app's window shows that size.
        for (frame, window) in [([1280, 768], [1280, 768]), ([1280, 800], [1280, 800])] {
            let max = Desktop {
                target: vec![window],
                others: Vec::new(),
                monitors: vec![[1920, 1080], [1280, 800]],
            };
            let e = check_window_size("Mail", frame, &max).unwrap_err();
            assert!(
                e.contains("fills a monitor (1280 x 800)") && e.contains("un-maximise Mail"),
                "{e}"
            );
        }
        assert_eq!(logical_size([2560, 1600], 2.0, 0, false), [1280, 800]);
        assert_eq!(logical_size([2560, 1600], 2.0, 0, true), [2560, 1600]);
        assert_eq!(logical_size([1920, 1080], 1.0, 1, false), [1080, 1920]);
        assert!(fills_monitor([1280, 800], [1280, 800]));
        assert!(fills_monitor([1200, 700], [1280, 800]));
        assert!(!fills_monitor([1100, 800], [1280, 800]));
        assert!(!fills_monitor([640, 800], [1280, 800]));
    }

    #[test]
    fn private_checks_latch_and_recheck() {
        use std::sync::{Arc, Mutex};
        let calls = Arc::new(Mutex::new(Vec::<[u32; 2]>::new()));
        let seen = calls.clone();
        let check: WindowCheck = Box::new(move |frame| {
            seen.lock().unwrap().push(frame);
            if frame == [320, 228] {
                Ok(())
            } else {
                Err("not a window of Mail".into())
            }
        });
        let mut p = PrivateStream::new(TargetBinding { pid: 5, start_time: 6 }, check);
        assert!(!p.trusted(), "not trusted before the first check");
        p.verify([320, 228]).unwrap();
        p.verify([320, 228]).unwrap();
        assert_eq!(
            calls.lock().unwrap().len(),
            1,
            "same size within RECHECK_EVERY: no new check"
        );
        assert!(p.trusted());
        // A pass older than RECHECK_EVERY is checked again.
        p.checked = Some(([320, 228], Instant::now().checked_sub(RECHECK_EVERY).unwrap()));
        p.verify([320, 228]).unwrap();
        assert_eq!(calls.lock().unwrap().len(), 2);
        // The size changed: checked again, refused, and refused for good.
        let e = p.verify([640, 480]).unwrap_err();
        assert!(
            e.contains("no further frames will be sent") && e.contains("restart the run to pick a window again"),
            "{e}"
        );
        assert!(p.verify([320, 228]).unwrap_err().contains("not a window of Mail"));
        assert_eq!(calls.lock().unwrap().len(), 3, "a latched failure checks nothing more");
        assert!(!p.trusted());
    }
}
