//! Input. Background mode: window messages posted to the bound target only
//! (the window under the point, or the target's focused window), checked
//! against the target's pid and start time; the pointer never moves.
//! Drive mode: SendInput records tagged with EVENT_TAG in dwExtraInfo,
//! refused while the user holds a modifier (keys the agent holds aside), kept
//! on the target's window in Private mode; what the agent holds is tracked
//! and released (`keys::drive`, `Input::release_all`).

use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::time::{Duration, Instant};

use freefall_client_core::backend::Input;
use freefall_client_core::offthread::INTERRUPTED;
use freefall_client_core::plan::{Held, PlannedEvent};
use freefall_client_core::privacy::TargetBinding;
use freefall_client_core::protocol::{Mode, Point};
use windows::Win32::Foundation::{HWND, LPARAM, POINT, WPARAM};
use windows::Win32::Graphics::Gdi::ScreenToClient;
use windows::Win32::System::Com::{CLSCTX_INPROC_SERVER, CoCreateInstance};
use windows::Win32::UI::Accessibility::{
    CUIAutomation, CUIAutomation8, IUIAutomation, IUIAutomation2, IUIAutomationElement, IUIAutomationTextPattern,
    IUIAutomationValuePattern, UIA_TextPatternId, UIA_ValuePatternId,
};
use windows::Win32::UI::Input::KeyboardAndMouse::{
    GetAsyncKeyState, GetKeyboardLayout, HKL, INPUT, INPUT_0, INPUT_KEYBOARD, INPUT_MOUSE, KEYBD_EVENT_FLAGS,
    KEYBDINPUT, MAPVK_VK_TO_VSC, MOUSE_EVENT_FLAGS, MOUSEINPUT, MapVirtualKeyW, SendInput, VIRTUAL_KEY, VkKeyScanExW,
};
use windows::Win32::UI::WindowsAndMessaging::{
    CWP_SKIPDISABLED, CWP_SKIPINVISIBLE, CWP_SKIPTRANSPARENT, ChildWindowFromPointEx, GUITHREADINFO, GetCursorPos,
    GetForegroundWindow, GetGUIThreadInfo, GetSystemMetrics, GetWindowThreadProcessId, IsHungAppWindow, PostMessageW,
    SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN, SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN, WindowFromPoint,
};
use windows::core::Interface;

use super::{monitor, probe};
use crate::background::{self, Msg};
use crate::keys::{self, EXTRA_INFO, Record};
use crate::winlist;

/// Live Drive-mode motion & interruption controls shared with the GUI.
#[derive(Clone)]
pub struct DriveControls {
    pub smooth_pointer: Arc<AtomicBool>,
    pub cursor_speed_bits: Arc<AtomicU64>,
    pub interrupt_on_input: bool,
    pub stop: Option<Arc<AtomicBool>>,
}

impl Default for DriveControls {
    fn default() -> Self {
        Self {
            smooth_pointer: Arc::new(AtomicBool::new(true)),
            cursor_speed_bits: Arc::new(AtomicU64::new(1.0f64.to_bits())),
            interrupt_on_input: true,
            stop: None,
        }
    }
}

/// Holds what the agent holds down in drive mode, so the modifier guard
/// skips it and `release_all` lets go of it.
#[derive(Default)]
pub struct WinInput {
    held: Held,
    /// The keyboard layout the keys still held went down with. They go up
    /// with it too: by then another window, with another layout, may be in
    /// front, where a punctuation key maps to another key or to none.
    held_layout: Option<HKL>,
    /// Lazily created for Drive-mode typing readback (#939 / #1072).
    uia: Option<IUIAutomation>,
    /// Live smooth-glide and interruption settings for Drive mode.
    controls: DriveControls,
}

impl WinInput {
    pub fn with_controls(controls: DriveControls) -> Self {
        Self {
            controls,
            ..Self::default()
        }
    }
}

const MAX_ANCESTOR_DEPTH: usize = 40;
/// Short COM timeout for Drive typing readback so a wedged window skips
/// verification promptly instead of stalling for Windows' 20 s default.
const READBACK_UIA_TIMEOUT_MS: u32 = 500;

#[derive(Clone, Copy)]
enum TextSource {
    TextPattern,
    ValuePattern,
}

struct Readback {
    element: IUIAutomationElement,
    source: TextSource,
    before: keys::FieldSnapshot,
}

/// True when `el` or any same-process ancestor is a password field, or when
/// that cannot be determined (fail-closed: secrets are never read).
fn is_password_or_under(uia: &IUIAutomation, el: &IUIAutomationElement, pid: u32) -> bool {
    // SAFETY: read-only UIA queries on a live element from this thread's client.
    unsafe {
        if el.CurrentIsPassword().map(|b| b.as_bool()).unwrap_or(true) {
            return true;
        }
        let Ok(walker) = uia.RawViewWalker() else {
            return true;
        };
        let mut cur = el.clone();
        for _ in 0..MAX_ANCESTOR_DEPTH {
            let Ok(parent) = walker.GetParentElement(&cur) else {
                return false;
            };
            let Ok(parent_pid) = parent.CurrentProcessId() else {
                return true;
            };
            if parent_pid as u32 != pid {
                return false;
            }
            if parent.CurrentIsPassword().map(|b| b.as_bool()).unwrap_or(true) {
                return true;
            }
            cur = parent;
        }
        true // deeper than MAX_ANCESTOR_DEPTH: fail closed
    }
}

fn read_text_pattern(tp: &IUIAutomationTextPattern) -> Option<(String, Option<String>)> {
    let cap = (keys::MAX_READBACK_CHARS + 1) as i32;
    // SAFETY: read-only UIA TextPattern queries on a verified non-password element.
    unsafe {
        let doc = tp.DocumentRange().ok()?.GetText(cap).ok()?.to_string();
        if doc.chars().count() > keys::MAX_READBACK_CHARS {
            return None;
        }
        let selection = match tp.GetSelection() {
            Ok(arr) if arr.Length().ok() == Some(1) => {
                let sel = arr.GetElement(0).ok()?.GetText(cap).ok()?.to_string();
                if sel.chars().count() > keys::MAX_READBACK_CHARS {
                    return None;
                }
                Some(sel)
            }
            _ => None,
        };
        Some((doc, selection))
    }
}

fn read_value_pattern(el: &IUIAutomationElement) -> Option<String> {
    // SAFETY: read-only UIA ValuePattern query on a verified non-password element.
    unsafe {
        let vp = el
            .GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId)
            .ok()?;
        let val = vp.CurrentValue().ok()?.to_string();
        (val.chars().count() <= keys::MAX_READBACK_CHARS).then_some(val)
    }
}

/// Total wall-clock cap for Drive readback polling so slow COM replies cannot
/// stack multiple 500 ms timeouts across polling iterations.
const READBACK_WALL_CAP_MS: u64 = keys::READBACK_WAIT_MS + 500;

/// True when the foreground window (or a Store app's hosted CoreWindow) is
/// already reported as not responding by Windows, so readback skips COM.
fn foreground_is_hung() -> bool {
    // SAFETY: plain non-blocking Win32 window queries.
    unsafe {
        let front = GetForegroundWindow();
        if front.0.is_null() {
            return false;
        }
        if IsHungAppWindow(front).as_bool() {
            return true;
        }
        let (_, owner_hwnd) = probe::owner_of(front);
        owner_hwnd != front.0 as isize && IsHungAppWindow(probe::hwnd(owner_hwnd)).as_bool()
    }
}

impl Readback {
    fn read_after(&self, uia: &IUIAutomation, target: Option<TargetBinding>) -> Option<String> {
        if foreground_is_hung() {
            return None;
        }
        // SAFETY: read-only UIA queries on the previously verified element.
        unsafe {
            let focused = uia.GetFocusedElement().ok()?;
            if !uia.CompareElements(&self.element, &focused).ok()?.as_bool() {
                return None;
            }
            let pid = self.element.CurrentProcessId().ok()? as u32;
            if let Some(t) = target
                && (pid != t.pid || probe::start_time(pid) != Some(t.start_time))
            {
                return None;
            }
            if is_password_or_under(uia, &self.element, pid) {
                return None;
            }
        }
        match self.source {
            TextSource::TextPattern => {
                // SAFETY: read-only pattern query on the previously verified element.
                let tp = unsafe {
                    self.element
                        .GetCurrentPatternAs::<IUIAutomationTextPattern>(UIA_TextPatternId)
                }
                .ok()?;
                read_text_pattern(&tp).map(|(text, _)| text)
            }
            TextSource::ValuePattern => read_value_pattern(&self.element),
        }
    }
}

fn err(what: &'static str) -> impl Fn(windows::core::Error) -> String {
    move |e| format!("input: {what}: {e}")
}

/// The window is the bound instance's (same pid, same start time). The
/// caller supplies a per-command start-time memo so repeated checks against
/// points of the same command do not open the process handle every time.
type StartTimeSource<'a> = &'a dyn Fn(u32) -> Option<u64>;

/// The window is the bound instance's (same pid, same start time).
/// Resolves Store app frames (`ApplicationFrameWindow` and their frame-host
/// children) through `probe::window_owner_pid` so Private mode recognizes a
/// foreground or clicked Store app without matching other Store apps (#413).
fn owned_by(h: HWND, target: TargetBinding, start_time: StartTimeSource<'_>) -> bool {
    !h.0.is_null() && probe::window_owner_pid(h) == target.pid && start_time(target.pid) == Some(target.start_time)
}

/// Top-level window ownership, including Store/UWP frames (`ApplicationFrameHost`).
fn top_owned_by(h: HWND, target: TargetBinding, start_time: StartTimeSource<'_>) -> bool {
    if h.0.is_null() {
        return false;
    }
    let (pid, _) = probe::owner_of(h);
    pid == target.pid && start_time(pid) == Some(target.start_time)
}

/// The target's control that takes keys: the thread's focused or caret child
/// window (drilling into an editable child when it is a wrapper container),
/// else the largest visible editable child belonging to the target (for
/// example Windows 11 Notepad's `RichEditD2DPT`, #1966), else the thread's
/// active window, else the topmost window. Every chosen handle must belong to
/// the target.
fn focus_window(target: TargetBinding, start_time: StartTimeSource<'_>) -> Result<HWND, String> {
    let windows = probe::windows();
    let top = winlist::paint_order(&windows, target)
        .last()
        .map(|(h, _)| probe::hwnd(*h))
        .ok_or("off_target_window")?;
    // A Store app's input thread is its CoreWindow's, not the frame host's.
    let top = probe::hwnd(probe::owner_of(top).1);
    // SAFETY: plain queries on a window of the target.
    unsafe {
        let thread = GetWindowThreadProcessId(top, None);
        let mut gui = GUITHREADINFO {
            cbSize: size_of::<GUITHREADINFO>() as u32,
            ..Default::default()
        };
        let (focus, caret, active) = if GetGUIThreadInfo(thread, &mut gui).is_ok() {
            (
                gui.hwndFocus.0 as isize,
                gui.hwndCaret.0 as isize,
                gui.hwndActive.0 as isize,
            )
        } else {
            (0, 0, 0)
        };
        let children = probe::child_windows(top);
        let h = probe::hwnd(winlist::key_target(
            focus,
            caret,
            active,
            top.0 as isize,
            target.pid,
            &children,
        ));
        if !owned_by(h, target, start_time) {
            return Err("off_target_window".into());
        }
        Ok(h)
    }
}

/// The target's deepest visible, enabled control at global point `(x, y)`,
/// ignoring any other app's window covering it (#795).
fn target_window_at(
    target: TargetBinding,
    x: f64,
    y: f64,
    start_time: StartTimeSource<'_>,
) -> Result<(HWND, POINT), String> {
    let windows = probe::windows();
    let top = winlist::window_at(&windows, target, x, y).ok_or("off_target_window")?;
    // A Store app's controls live under its CoreWindow, not the frame host.
    let (pid, root) = probe::owner_of(probe::hwnd(top));
    if pid != target.pid {
        return Err("off_target_window".into());
    }
    let mut h = probe::hwnd(root);
    if !owned_by(h, target, start_time) {
        return Err("off_target_window".into());
    }
    let screen = POINT {
        x: x.floor() as i32,
        y: y.floor() as i32,
    };
    let flags = CWP_SKIPINVISIBLE | CWP_SKIPDISABLED | CWP_SKIPTRANSPARENT;
    for _ in 0..32 {
        let mut client = screen;
        // SAFETY: plain coordinate transform and child hit-test on a window owned by target.
        let child = unsafe {
            if !ScreenToClient(h, &mut client).as_bool() {
                break;
            }
            ChildWindowFromPointEx(h, client, flags)
        };
        if child.0.is_null() || child == h {
            break;
        }
        if !owned_by(child, target, start_time) {
            return Err("off_target_window".into());
        }
        h = child;
    }
    Ok((h, screen))
}

fn post(h: HWND, msg: u32, wparam: usize, lparam: isize) -> Result<(), String> {
    // SAFETY: PostMessageW copies the values; the window was checked to be the target's.
    unsafe { PostMessageW(Some(h), msg, WPARAM(wparam), LPARAM(lparam)) }.map_err(err("post"))
}

fn background(events: &[PlannedEvent], target: TargetBinding) -> Result<&'static str, String> {
    let msgs = background::messages(events)?;
    // Remembered only between pauses: after a sleep the target may have
    // exited and its pid been reused, so its start time is read again.
    let mut start_time = probe::memo_start_time();
    let mut focus: Option<HWND> = None;
    for m in msgs {
        match m {
            Msg::Mouse { msg, x, y, wparam } => {
                let (h, screen) = target_window_at(target, x, y, &start_time)?;
                let mut client = screen;
                // SAFETY: valid window and out pointer.
                unsafe {
                    let _ = ScreenToClient(h, &mut client);
                }
                post(h, msg, wparam, background::point_lparam(client.x, client.y))?;
            }
            Msg::Wheel { msg, x, y, delta } => {
                let (h, screen) = target_window_at(target, x, y, &start_time)?;
                post(
                    h,
                    msg,
                    ((delta as u16) as usize) << 16,
                    background::point_lparam(screen.x, screen.y),
                )?;
            }
            Msg::Key { msg, vk } => {
                let h = match focus {
                    Some(h) => h,
                    None => *focus.insert(focus_window(target, &start_time)?),
                };
                // SAFETY: a pure mapping call.
                let scan = unsafe { MapVirtualKeyW(vk as u32, MAPVK_VK_TO_VSC) };
                let extended = keys::EXTENDED_VKS.contains(&vk);
                post(h, msg, vk as usize, background::key_lparam(msg, scan, extended))?;
            }
            Msg::Char { unit } => {
                let h = match focus {
                    Some(h) => h,
                    None => *focus.insert(focus_window(target, &start_time)?),
                };
                post(h, background::WM_CHAR, unit as usize, 1)?;
            }
            Msg::Sleep { ms } => {
                std::thread::sleep(Duration::from_millis(ms));
                start_time = probe::memo_start_time();
            }
        }
    }
    Ok("pid-events")
}

fn input(r: &Record) -> Option<INPUT> {
    Some(match *r {
        Record::Mouse { dx, dy, data, flags } => INPUT {
            r#type: INPUT_MOUSE,
            Anonymous: INPUT_0 {
                mi: MOUSEINPUT {
                    dx,
                    dy,
                    mouseData: data as u32,
                    dwFlags: MOUSE_EVENT_FLAGS(flags),
                    time: 0,
                    dwExtraInfo: EXTRA_INFO,
                },
            },
        },
        Record::Key { vk, scan, flags } => INPUT {
            r#type: INPUT_KEYBOARD,
            Anonymous: INPUT_0 {
                ki: KEYBDINPUT {
                    wVk: VIRTUAL_KEY(vk),
                    wScan: scan,
                    dwFlags: KEYBD_EVENT_FLAGS(flags),
                    time: 0,
                    dwExtraInfo: EXTRA_INFO,
                },
            },
        },
        Record::Sleep { .. } => return None,
    })
}

/// One SendInput call; returns how many records Windows accepted.
fn send(records: &[Record]) -> usize {
    let inputs: Vec<INPUT> = records.iter().filter_map(input).collect();
    if inputs.is_empty() {
        return records.len();
    }
    // SAFETY: a slice of fully initialized INPUT records.
    unsafe { SendInput(&inputs, size_of::<INPUT>() as i32) as usize }
}

/// The virtual screen and the foreground thread's keyboard layout.
fn screen_and_layout() -> (keys::VirtualScreen, HKL) {
    // SAFETY: system metrics and the foreground window handle are plain reads.
    let (screen, front) = unsafe {
        (
            [
                GetSystemMetrics(SM_XVIRTUALSCREEN),
                GetSystemMetrics(SM_YVIRTUALSCREEN),
                GetSystemMetrics(SM_CXVIRTUALSCREEN),
                GetSystemMetrics(SM_CYVIRTUALSCREEN),
            ],
            GetForegroundWindow(),
        )
    };
    // A Store app's input thread is its CoreWindow's, not the frame host's (#413).
    let input_win = if front.0.is_null() {
        front
    } else {
        probe::hwnd(probe::owner_of(front).1)
    };
    // SAFETY: querying the thread and keyboard layout of a window handle is a plain read.
    let layout = unsafe { GetKeyboardLayout(GetWindowThreadProcessId(input_win, None)) };
    (screen, layout)
}

fn layout_fn(layout: HKL) -> impl Fn(char) -> Option<i16> {
    move |c| {
        let mut units = [0u16; 2];
        // SAFETY: VkKeyScanExW is a pure lookup in the layout.
        (c.encode_utf16(&mut units).len() == 1).then(|| unsafe { VkKeyScanExW(units[0], layout) })
    }
}

impl WinInput {
    fn uia(&mut self) -> Option<&IUIAutomation> {
        if self.uia.is_none() {
            // SAFETY: COM (MTA) is initialized by win::init; failure only skips readback.
            // Prefer CUIAutomation8 / IUIAutomation2 so transaction and connection
            // timeouts stay bounded instead of blocking 20 s on a hung window.
            self.uia = unsafe {
                CoCreateInstance::<_, IUIAutomation2>(&CUIAutomation8, None, CLSCTX_INPROC_SERVER)
                    .ok()
                    .and_then(|uia2| {
                        let _ = uia2.SetTransactionTimeout(READBACK_UIA_TIMEOUT_MS);
                        let _ = uia2.SetConnectionTimeout(READBACK_UIA_TIMEOUT_MS);
                        uia2.cast::<IUIAutomation>().ok()
                    })
                    .or_else(|| CoCreateInstance(&CUIAutomation, None, CLSCTX_INPROC_SERVER).ok())
            };
        }
        self.uia.as_ref()
    }

    fn begin_readback(&mut self, target: Option<TargetBinding>) -> Option<Readback> {
        if foreground_is_hung() {
            return None;
        }
        let uia = self.uia()?;
        // SAFETY: read-only UIA queries; password fields and other processes
        // in Private mode are refused before reading any value.
        let el = unsafe { uia.GetFocusedElement() }.ok()?;
        let pid = unsafe { el.CurrentProcessId() }.ok()? as u32;
        if let Some(t) = target
            && (pid != t.pid || probe::start_time(pid) != Some(t.start_time))
        {
            return None;
        }
        let control_type = unsafe { el.CurrentControlType() }.ok()?.0;
        if !keys::reads_back_control(control_type) || is_password_or_under(uia, &el, pid) {
            return None;
        }
        // Prefer TextPattern when supported (Notepad, RichEdit, XAML, browsers):
        // if it fails or exceeds the cap, skip rather than falling back to a
        // potentially truncated ValuePattern.
        if let Ok(tp) = unsafe { el.GetCurrentPatternAs::<IUIAutomationTextPattern>(UIA_TextPatternId) } {
            let (text, selection) = read_text_pattern(&tp)?;
            return Some(Readback {
                element: el,
                source: TextSource::TextPattern,
                before: keys::FieldSnapshot { text, selection },
            });
        }
        let text = read_value_pattern(&el)?;
        Some(Readback {
            element: el,
            source: TextSource::ValuePattern,
            before: keys::FieldSnapshot { text, selection: None },
        })
    }

    fn drive(&mut self, events: &[PlannedEvent], target: Option<TargetBinding>) -> Result<&'static str, String> {
        // SAFETY: GetAsyncKeyState only reads key state.
        keys::modifier_guard(
            &|vk| unsafe { GetAsyncKeyState(vk as i32) } < 0,
            &keys::held_vks(&self.held),
        )?;
        let mut cursor_pos = POINT::default();
        // SAFETY: plain cursor position query.
        let cursor_start =
            unsafe { GetCursorPos(&mut cursor_pos).is_ok() }.then_some((cursor_pos.x as f64, cursor_pos.y as f64));
        if let Some(target) = target {
            // Private mode: the pointer and the keys stay on the bound app,
            // as in background mode. Checked before anything is sent, so
            // one start-time read per pid serves every point.
            let start_time = probe::memo_start_time();
            // SAFETY: plain read; result is checked before use.
            let front = unsafe { GetForegroundWindow() };
            let on_target = |x: f64, y: f64| {
                // SAFETY: a plain query; the window is checked against the target.
                owned_by(
                    unsafe {
                        WindowFromPoint(POINT {
                            x: x.floor() as i32,
                            y: y.floor() as i32,
                        })
                    },
                    target,
                    &start_time,
                )
            };
            keys::require_on_target(
                events,
                (cursor_pos.x as f64, cursor_pos.y as f64),
                &on_target,
                top_owned_by(front, target, &start_time),
            )?;
        }
        let expected = keys::readback_target(events, &self.held);
        let readback = expected.as_deref().and_then(|_| self.begin_readback(target));
        let (screen, front_layout) = screen_and_layout();
        let layout = self.held_layout.unwrap_or(front_layout);
        // Checked again before each typed character after the first (#939
        // review) and between smooth-glide steps: Esc twice, Stop, and (when
        // enabled) user input stop immediately.
        let interrupt_on_input = self.controls.interrupt_on_input;
        let stop_flag = self.controls.stop.clone();
        let user_input = || {
            if interrupt_on_input {
                monitor::user_input_count()
            } else {
                monitor::signals().0
            }
        };
        let input_at_start = user_input();
        let (stops_at_start, takeovers_at_start) = monitor::signals();
        let raw_input_at_start = monitor::user_input_count();
        // SAFETY: GetAsyncKeyState only reads key state.
        let modifiers =
            |held: &Held| keys::modifier_guard(&|vk| unsafe { GetAsyncKeyState(vk as i32) } < 0, &keys::held_vks(held));
        // SAFETY: a plain read.
        let front = || unsafe { GetForegroundWindow() }.0 as isize;
        // Never remembered: this runs between typed characters, and the
        // target may exit and its pid be reused partway through a line.
        let on_target = |w: isize| target.is_none_or(|t| owned_by(HWND(w as *mut _), t, &probe::start_time));
        let mut watch = keys::TypingWatch::new(&user_input, &modifiers, &front, &on_target);
        let glide = keys::GlideConfig {
            enabled: self.controls.smooth_pointer.load(Ordering::Relaxed),
            speed_factor: f64::from_bits(self.controls.cursor_speed_bits.load(Ordering::Relaxed)),
        };
        let allow_point = |x: f64, y: f64| -> bool {
            let Some(t) = target else {
                return true;
            };
            // SAFETY: plain query; Private mode only glides through pixels owned by target.
            owned_by(
                unsafe {
                    WindowFromPoint(POINT {
                        x: x.floor() as i32,
                        y: y.floor() as i32,
                    })
                },
                t,
                &probe::start_time,
            )
        };
        let driven = keys::drive_with_glide(
            events,
            screen,
            &layout_fn(layout),
            &mut self.held,
            cursor_start,
            glide,
            &allow_point,
            &mut send,
            &mut |ms| std::thread::sleep(Duration::from_millis(ms)),
            &mut |ms, held| {
                std::thread::sleep(Duration::from_millis(ms));
                if stop_flag.as_ref().is_some_and(|s| s.load(Ordering::SeqCst)) {
                    return Err(INTERRUPTED.into());
                }
                watch.check(held)
            },
            &mut |ms, _held| {
                std::thread::sleep(Duration::from_millis(ms));
                if stop_flag.as_ref().is_some_and(|s| s.load(Ordering::SeqCst)) {
                    return Err(INTERRUPTED.into());
                }
                let (stops, takeovers) = monitor::signals();
                if stops == u64::MAX || stops != stops_at_start {
                    return Err(INTERRUPTED.into());
                }
                if interrupt_on_input
                    && (takeovers != takeovers_at_start || monitor::user_input_count() != raw_input_at_start)
                {
                    return Err(INTERRUPTED.into());
                }
                Ok(())
            },
        );
        self.held_layout = (!self.held.is_empty()).then_some(layout);
        driven?;
        // Verify that the typed text actually landed in the focused field when
        // UI Automation can read it (#939 / #1072).
        if let (Some(expected), Some(rb), Some(uia)) = (expected.as_deref(), readback, self.uia.as_ref()) {
            let deadline = Instant::now() + Duration::from_millis(READBACK_WALL_CAP_MS);
            keys::verify_typed(
                &rb.before,
                expected,
                &mut || {
                    if Instant::now() >= deadline {
                        return None;
                    }
                    let count = user_input();
                    if count == u64::MAX || count != input_at_start {
                        return None;
                    }
                    rb.read_after(uia, target)
                },
                &mut |ms| std::thread::sleep(Duration::from_millis(ms)),
            )?;
        }
        Ok("hid-events")
    }
}

impl Input for WinInput {
    fn name(&self) -> &'static str {
        "win32"
    }

    fn pointer(&self) -> Option<Point> {
        let mut p = POINT::default();
        // SAFETY: a valid out pointer. Per-monitor DPI aware: physical pixels.
        unsafe { GetCursorPos(&mut p) }.ok()?;
        Some(Point {
            x: p.x as f64,
            y: p.y as f64,
        })
    }

    fn post(
        &mut self,
        events: &[PlannedEvent],
        mode: Mode,
        target: Option<TargetBinding>,
    ) -> Result<&'static str, String> {
        match mode {
            Mode::Background => background(events, target.ok_or("no_target_app")?),
            Mode::Drive => self.drive(events, target),
            Mode::DryRun | Mode::Guide => Err("bad_command: nothing is posted in this mode".into()),
        }
    }

    fn held(&self) -> Vec<String> {
        self.held.names()
    }

    fn release_all(&mut self) -> Result<Vec<String>, String> {
        self.release_with(keys::release_records)
    }

    fn let_go(&mut self) -> Result<Vec<String>, String> {
        self.release_with(keys::let_go_records)
    }

    fn open(&mut self, target: &str) -> Result<&'static str, String> {
        open_target_windows(target, self.controls.stop.as_deref())?;
        Ok("noop")
    }

    fn copy_png(&mut self, png_b64: &str) -> Result<&'static str, String> {
        let bytes = decode_base64(png_b64).ok_or("bad_command: invalid base64 png")?;
        copy_png_to_clipboard(&bytes)?;
        Ok("noop")
    }
}

type Records = fn(&Held, keys::VirtualScreen, &dyn Fn(char) -> Option<i16>) -> Vec<keys::Record>;

impl WinInput {
    fn release_with(&mut self, records_for: Records) -> Result<Vec<String>, String> {
        if self.held.is_empty() {
            return Ok(Vec::new());
        }
        let names = self.held.names();
        let (screen, front_layout) = screen_and_layout();
        let layout = self.held_layout.take().unwrap_or(front_layout);
        let records = records_for(&self.held, screen, &layout_fn(layout));
        // Forget them either way: retrying a blocked release would only repeat.
        self.held.clear();
        if send(&records) < records.len() {
            return Err(format!("input: Windows blocked releasing {}", names.join(", ")));
        }
        Ok(names)
    }
}

fn open_target_windows(name: &str, stop: Option<&AtomicBool>) -> Result<(), String> {
    use std::path::{Path, PathBuf};
    use windows::Win32::UI::Shell::ShellExecuteW;
    use windows::Win32::UI::WindowsAndMessaging::{GetForegroundWindow, SW_SHOWNORMAL};
    use windows::core::{PCWSTR, w};

    use crate::ui::open_target::{self, OpenTarget};

    let (stops_at_start, _) = monitor::signals();
    if stops_at_start == u64::MAX || stop.is_some_and(|s| s.load(Ordering::Acquire)) {
        return Err(INTERRUPTED.into());
    }

    let home = std::env::var_os("USERPROFILE")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(r"C:\"));
    let target = open_target::resolve(name, &home, &|p: &Path| p.is_dir())?;

    let to_wide = |s: &str| -> Vec<u16> { s.encode_utf16().chain(std::iter::once(0)).collect() };
    match target {
        OpenTarget::Link(url) => {
            let w_url = to_wide(&url);
            // SAFETY: validated http/https/mailto URL.
            let res = unsafe {
                ShellExecuteW(
                    None,
                    w!("open"),
                    PCWSTR(w_url.as_ptr()),
                    PCWSTR::null(),
                    PCWSTR::null(),
                    SW_SHOWNORMAL,
                )
            };
            if res.0 as isize <= 32 {
                return Err(format!("open_failed: could not open link {url}"));
            }
            if !sleep_interruptible(Duration::from_millis(200), stop, stops_at_start) {
                return Err(INTERRUPTED.into());
            }
            Ok(())
        }
        OpenTarget::Folder(dir) => {
            let s = dir.to_string_lossy();
            let w_dir = to_wide(&s);
            // SAFETY: existing directory validated above.
            let res = unsafe {
                ShellExecuteW(
                    None,
                    w!("explore"),
                    PCWSTR(w_dir.as_ptr()),
                    PCWSTR::null(),
                    PCWSTR::null(),
                    SW_SHOWNORMAL,
                )
            };
            if res.0 as isize <= 32 {
                return Err(format!("open_failed: could not open folder {s}"));
            }
            if !sleep_interruptible(Duration::from_millis(200), stop, stops_at_start) {
                return Err(INTERRUPTED.into());
            }
            Ok(())
        }
        OpenTarget::App(app) => {
            // 1. Fast path: focus or restore an already-running window using direct
            //    name and built-in aliases ("Microsoft Edge" -> msedge.exe) without
            //    scanning Start Menu directories on disk.
            let base_candidates = open_target::running_exe_candidates(&app, None);
            let raws = probe::raw_windows();
            if let Some((hwnd_raw, iconic)) = winlist::find_app_window(&raws, &base_candidates, &probe::image_path) {
                bring_window_to_front(probe::hwnd(hwnd_raw), iconic);
                if !sleep_interruptible(Duration::from_millis(120), stop, stops_at_start) {
                    return Err(INTERRUPTED.into());
                }
                return Ok(());
            }

            // 1b. Resolve Start Menu `.lnk` target once; if it names another real
            //     GUI executable (e.g. a third-party app whose shortcut label differs
            //     from its `.exe`), check the already-captured window list before launching.
            let shortcut = find_start_menu_shortcut(&app);
            let shortcut_target = shortcut.as_deref().and_then(resolve_shortcut_target);
            let candidates = open_target::running_exe_candidates(&app, shortcut_target.as_deref());
            if candidates.len() > base_candidates.len()
                && let Some((hwnd_raw, iconic)) = winlist::find_app_window(&raws, &candidates, &probe::image_path)
            {
                bring_window_to_front(probe::hwnd(hwnd_raw), iconic);
                if !sleep_interruptible(Duration::from_millis(120), stop, stops_at_start) {
                    return Err(INTERRUPTED.into());
                }
                return Ok(());
            }

            // Capture foreground HWND before launch so we can detect when a newly
            // started app actually creates and shows its window.
            // SAFETY: read-only foreground query.
            let before_fg = unsafe { GetForegroundWindow() }.0 as isize;
            let mut launched = false;

            // 2. Look up a Start Menu `.lnk` shortcut matching the app name.
            if let Some(lnk) = shortcut {
                let s = lnk.to_string_lossy();
                let w_lnk = to_wide(&s);
                let res = unsafe {
                    ShellExecuteW(
                        None,
                        w!("open"),
                        PCWSTR(w_lnk.as_ptr()),
                        PCWSTR::null(),
                        PCWSTR::null(),
                        SW_SHOWNORMAL,
                    )
                };
                if res.0 as isize > 32 {
                    launched = true;
                }
            }
            // 3. Built-in / well-known Windows apps.
            if !launched && let Some(exe) = open_target::builtin_windows_app(&app) {
                let w_exe = to_wide(exe);
                let res = unsafe {
                    ShellExecuteW(
                        None,
                        w!("open"),
                        PCWSTR(w_exe.as_ptr()),
                        PCWSTR::null(),
                        PCWSTR::null(),
                        SW_SHOWNORMAL,
                    )
                };
                if res.0 as isize > 32 {
                    launched = true;
                }
            }
            if !launched {
                return Err(format!("open_not_found: app {app:?} not found"));
            }
            // ShellExecuteW returns asynchronously before heavy apps (Edge, Chrome,
            // VS Code) create their first window. Wait briefly so the next turn's
            // screenshot sees the launched window instead of re-issuing `open`.
            if !wait_for_launched_window(&candidates, before_fg, stop, stops_at_start) {
                return Err(INTERRUPTED.into());
            }
            Ok(())
        }
    }
}

fn sleep_interruptible(duration: Duration, stop: Option<&AtomicBool>, stops_at_start: u64) -> bool {
    let deadline = Instant::now() + duration;
    loop {
        if stop.is_some_and(|s| s.load(Ordering::Acquire)) {
            return false;
        }
        let (stops, _) = monitor::signals();
        if stops == u64::MAX || stops != stops_at_start {
            return false;
        }
        let now = Instant::now();
        if now >= deadline {
            return true;
        }
        std::thread::sleep((deadline - now).min(Duration::from_millis(25)));
    }
}

fn bring_window_to_front(h: windows::Win32::Foundation::HWND, iconic: bool) {
    use windows::Win32::System::Threading::{AttachThreadInput, GetCurrentThreadId};
    use windows::Win32::UI::WindowsAndMessaging::{
        ASFW_ANY, AllowSetForegroundWindow, BringWindowToTop, GetForegroundWindow, GetWindowThreadProcessId,
        IsHungAppWindow, IsIconic, SW_RESTORE, SW_SHOW, SetForegroundWindow, ShowWindow,
    };

    // SAFETY: Win32 window activation calls on a live HWND from EnumWindows.
    unsafe {
        if iconic || IsIconic(h).as_bool() {
            let _ = ShowWindow(h, SW_RESTORE);
        } else {
            let _ = ShowWindow(h, SW_SHOW);
        }
        let _ = AllowSetForegroundWindow(ASFW_ANY);
        let _ = BringWindowToTop(h);
        let _ = SetForegroundWindow(h);
        if GetForegroundWindow() == h {
            return;
        }
        // Windows' foreground lock may hold back SetForegroundWindow when the
        // current process is not foreground. Briefly attach to a responsive
        // foreground window's input queue (never a hung window) to hand focus
        // cleanly, then always detach.
        let fg = GetForegroundWindow();
        if fg.is_invalid() || IsHungAppWindow(fg).as_bool() || IsHungAppWindow(h).as_bool() {
            return;
        }
        let fg_tid = GetWindowThreadProcessId(fg, None);
        let cur_tid = GetCurrentThreadId();
        let attached = fg_tid != 0 && fg_tid != cur_tid && AttachThreadInput(cur_tid, fg_tid, true).as_bool();
        let _ = BringWindowToTop(h);
        let _ = SetForegroundWindow(h);
        if attached {
            let _ = AttachThreadInput(cur_tid, fg_tid, false);
        }
    }
}

fn wait_for_launched_window(
    candidates: &[String],
    before_fg: isize,
    stop: Option<&AtomicBool>,
    stops_at_start: u64,
) -> bool {
    use windows::Win32::UI::WindowsAndMessaging::{
        GWL_EXSTYLE, GetForegroundWindow, GetWindowLongPtrW, WS_EX_TOOLWINDOW,
    };

    let self_pid = std::process::id();
    let deadline = Instant::now() + Duration::from_millis(2500);
    while Instant::now() < deadline {
        if stop.is_some_and(|s| s.load(Ordering::Acquire)) {
            return false;
        }
        let (stops, _) = monitor::signals();
        if stops == u64::MAX || stops != stops_at_start {
            return false;
        }
        let raws = probe::raw_windows();
        if let Some((hwnd_raw, iconic)) = winlist::find_app_window(&raws, candidates, &probe::image_path) {
            bring_window_to_front(probe::hwnd(hwnd_raw), iconic);
            return sleep_interruptible(Duration::from_millis(180), stop, stops_at_start);
        }
        // SAFETY: read-only foreground & style queries.
        let fg = unsafe { GetForegroundWindow() };
        let fg_raw = fg.0 as isize;
        if fg_raw != 0 && fg_raw != before_fg {
            let (fg_pid, _) = probe::owner_of(fg);
            let ex = unsafe { GetWindowLongPtrW(fg, GWL_EXSTYLE) } as u32;
            let is_tool = ex & WS_EX_TOOLWINDOW.0 != 0;
            if fg_pid != 0 && fg_pid != self_pid && !is_tool && !winlist::is_shell_window(&probe::class_name(fg)) {
                return sleep_interruptible(Duration::from_millis(180), stop, stops_at_start);
            }
        }
        if !sleep_interruptible(Duration::from_millis(50), stop, stops_at_start) {
            return false;
        }
    }
    true
}

fn resolve_shortcut_target(lnk: &std::path::Path) -> Option<String> {
    // Cap the read at 256 KB; real Windows `.lnk` files are a few KB.
    let meta = std::fs::metadata(lnk).ok()?;
    if meta.len() > 256 * 1024 {
        return None;
    }
    let bytes = std::fs::read(lnk).ok()?;
    crate::ui::open_target::parse_lnk_target(&bytes)
}

fn find_start_menu_shortcut(app: &str) -> Option<std::path::PathBuf> {
    use std::path::PathBuf;
    let needle = app.trim().to_lowercase();
    let needle = needle.strip_suffix(".exe").unwrap_or(&needle).trim();
    if needle.is_empty() {
        return None;
    }
    let allow_fuzzy = needle.chars().count() >= 3 || (!needle.is_ascii() && needle.chars().count() >= 2);
    let mut stack: Vec<(PathBuf, usize)> = Vec::new();
    if let Some(ad) = std::env::var_os("APPDATA") {
        stack.push((PathBuf::from(ad).join(r"Microsoft\Windows\Start Menu\Programs"), 0));
    }
    if let Some(pd) = std::env::var_os("ProgramData") {
        stack.push((PathBuf::from(pd).join(r"Microsoft\Windows\Start Menu\Programs"), 0));
    }
    let mut fuzzy_matches: Vec<PathBuf> = Vec::new();
    while let Some((dir, depth)) = stack.pop() {
        if depth > 6 {
            continue;
        }
        let Ok(entries) = std::fs::read_dir(&dir) else { continue };
        for entry in entries.flatten() {
            let Ok(ft) = entry.file_type() else { continue };
            let path = entry.path();
            if ft.is_dir() && !ft.is_symlink() {
                stack.push((path, depth + 1));
            } else if ft.is_file()
                && path
                    .extension()
                    .and_then(|e| e.to_str())
                    .is_some_and(|e| e.eq_ignore_ascii_case("lnk"))
                && let Some(stem) = path.file_stem().and_then(|s| s.to_str())
            {
                let low = stem.to_lowercase();
                if !crate::ui::open_target::shortcut_allowed(&low, needle) {
                    continue; // an uninstaller is never what `open "App"` means
                }
                if low == needle {
                    return Some(path);
                }
                if allow_fuzzy && low.contains(needle) {
                    fuzzy_matches.push(path);
                }
            }
        }
    }
    if fuzzy_matches.len() == 1 {
        fuzzy_matches.into_iter().next()
    } else {
        None
    }
}

fn decode_base64(input: &str) -> Option<Vec<u8>> {
    let clean: Vec<u8> = input.bytes().filter(|b| !b.is_ascii_whitespace()).collect();
    if clean.is_empty() || clean.len() % 4 != 0 {
        return None;
    }
    let val = |b: u8| -> Option<u8> {
        match b {
            b'A'..=b'Z' => Some(b - b'A'),
            b'a'..=b'z' => Some(b - b'a' + 26),
            b'0'..=b'9' => Some(b - b'0' + 52),
            b'+' => Some(62),
            b'/' => Some(63),
            _ => None,
        }
    };
    let mut out = Vec::with_capacity(clean.len() / 4 * 3);
    let mut pad_seen = false;
    for chunk in clean.chunks_exact(4) {
        if pad_seen {
            return None;
        }
        let a = val(chunk[0])?;
        let b = val(chunk[1])?;
        out.push((a << 2) | (b >> 4));
        if chunk[2] == b'=' {
            if chunk[3] != b'=' {
                return None;
            }
            pad_seen = true;
        } else {
            let c = val(chunk[2])?;
            out.push((b << 4) | (c >> 2));
            if chunk[3] == b'=' {
                pad_seen = true;
            } else {
                let d = val(chunk[3])?;
                out.push((c << 6) | d);
            }
        }
    }
    Some(out)
}

fn copy_png_to_clipboard(png: &[u8]) -> Result<(), String> {
    use windows::Win32::Foundation::{GlobalFree, HANDLE};
    use windows::Win32::Graphics::Gdi::{BI_RGB, BITMAPINFOHEADER};
    use windows::Win32::Graphics::Imaging::{
        CLSID_WICImagingFactory, GUID_WICPixelFormat32bppBGRA, IWICImagingFactory, WICDecodeMetadataCacheOnLoad,
    };
    use windows::Win32::System::Com::StructuredStorage::CreateStreamOnHGlobal;
    use windows::Win32::System::Com::{CLSCTX_INPROC_SERVER, CoCreateInstance, STREAM_SEEK_SET};
    use windows::Win32::System::DataExchange::{
        CloseClipboard, EmptyClipboard, OpenClipboard, RegisterClipboardFormatW, SetClipboardData,
    };
    use windows::Win32::System::Memory::{GMEM_MOVEABLE, GlobalAlloc, GlobalLock, GlobalUnlock};
    use windows::Win32::System::Ole::CF_DIB;
    use windows::core::w;

    let alloc_copy = |bytes: &[u8]| -> Option<HANDLE> {
        unsafe {
            let h = GlobalAlloc(GMEM_MOVEABLE, bytes.len()).ok()?;
            let ptr = GlobalLock(h);
            if ptr.is_null() {
                let _ = GlobalFree(Some(h));
                return None;
            }
            std::ptr::copy_nonoverlapping(bytes.as_ptr(), ptr as *mut u8, bytes.len());
            let _ = GlobalUnlock(h);
            Some(HANDLE(h.0))
        }
    };

    // Optionally decode PNG -> bottom-up 32bpp CF_DIB via WIC for universal paste compatibility.
    let dib_bytes: Option<Vec<u8>> = (|| unsafe {
        let factory: IWICImagingFactory =
            CoCreateInstance(&CLSID_WICImagingFactory, None, CLSCTX_INPROC_SERVER).ok()?;
        let stream = CreateStreamOnHGlobal(windows::Win32::Foundation::HGLOBAL::default(), true).ok()?;
        let mut written = 0u32;
        stream
            .Write(png.as_ptr().cast(), png.len() as u32, Some(&mut written))
            .ok()
            .ok()?;
        stream.Seek(0, STREAM_SEEK_SET, None).ok()?;
        let decoder = factory
            .CreateDecoderFromStream(&stream, std::ptr::null(), WICDecodeMetadataCacheOnLoad)
            .ok()?;
        let frame = decoder.GetFrame(0).ok()?;
        let conv = factory.CreateFormatConverter().ok()?;
        conv.Initialize(
            &frame,
            &GUID_WICPixelFormat32bppBGRA,
            windows::Win32::Graphics::Imaging::WICBitmapDitherTypeNone,
            None,
            0.0,
            windows::Win32::Graphics::Imaging::WICBitmapPaletteTypeCustom,
        )
        .ok()?;
        let mut w_px = 0u32;
        let mut h_px = 0u32;
        conv.GetSize(&mut w_px, &mut h_px).ok()?;
        if w_px == 0 || h_px == 0 || (w_px as u64).saturating_mul(h_px as u64) > 16_000_000 {
            return None;
        }
        let stride = w_px.checked_mul(4)?;
        let row_len = stride as usize;
        let total = row_len.checked_mul(h_px as usize)?;
        let mut top_down = vec![0u8; total];
        conv.CopyPixels(std::ptr::null(), stride, &mut top_down).ok()?;
        // Standard Windows CF_DIB is bottom-up (positive biHeight) for maximum paste compatibility.
        let mut pixels = vec![0u8; total];
        for y in 0..(h_px as usize) {
            let src_y = (h_px as usize) - 1 - y;
            pixels[y * row_len..(y + 1) * row_len].copy_from_slice(&top_down[src_y * row_len..(src_y + 1) * row_len]);
        }
        let hdr = BITMAPINFOHEADER {
            biSize: size_of::<BITMAPINFOHEADER>() as u32,
            biWidth: w_px as i32,
            biHeight: h_px as i32,
            biPlanes: 1,
            biBitCount: 32,
            biCompression: BI_RGB.0,
            biSizeImage: pixels.len() as u32,
            ..Default::default()
        };
        let mut out = Vec::with_capacity(size_of::<BITMAPINFOHEADER>() + pixels.len());
        let hdr_bytes = std::slice::from_raw_parts(
            &hdr as *const BITMAPINFOHEADER as *const u8,
            size_of::<BITMAPINFOHEADER>(),
        );
        out.extend_from_slice(hdr_bytes);
        out.extend_from_slice(&pixels);
        Some(out)
    })();

    // SAFETY: Win32 clipboard sequence; retry briefly if another app holds the clipboard.
    unsafe {
        let mut opened = false;
        let mut last_err = String::new();
        for _ in 0..5 {
            match OpenClipboard(None) {
                Ok(()) => {
                    opened = true;
                    break;
                }
                Err(e) => {
                    last_err = format!("clipboard: {e}");
                    std::thread::sleep(std::time::Duration::from_millis(15));
                }
            }
        }
        if !opened {
            return Err(last_err);
        }
        let _ = EmptyClipboard();
        let mut wrote = false;
        let png_fmt = RegisterClipboardFormatW(w!("PNG"));
        if png_fmt != 0
            && let Some(h) = alloc_copy(png)
        {
            if SetClipboardData(png_fmt, Some(h)).is_ok() {
                wrote = true;
            } else {
                let _ = GlobalFree(Some(windows::Win32::Foundation::HGLOBAL(h.0)));
            }
        }
        if let Some(dib) = dib_bytes
            && let Some(h) = alloc_copy(&dib)
        {
            if SetClipboardData(CF_DIB.0 as u32, Some(h)).is_ok() {
                wrote = true;
            } else {
                let _ = GlobalFree(Some(windows::Win32::Foundation::HGLOBAL(h.0)));
            }
        }
        let _ = CloseClipboard();
        if !wrote {
            return Err("clipboard: could not write image".into());
        }
    }
    Ok(())
}
