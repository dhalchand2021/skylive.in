//! Low-level keyboard/mouse hooks on their own message-pump thread. The
//! callback records only input kinds (never typed text) and wakes delivery
//! immediately; it never blocks the system hook chain on a network call.

use std::cell::RefCell;
use std::collections::VecDeque;
use std::ffi::c_void;
use std::ptr::null_mut;
use std::sync::{Arc, Condvar, Mutex, mpsc};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

use freefall_client_core::safety::{Decision, EVENT_TAG, InputArbiter, UserEvent, UserEventKind};

type Handle = *mut c_void;
type HookProc = unsafe extern "system" fn(i32, usize, isize) -> isize;

#[repr(C)]
struct Message {
    hwnd: Handle, message: u32, wparam: usize, lparam: isize,
    time: u32, point: [i32; 2], private: u32,
}
impl Default for Message {
    fn default() -> Self {
        Self { hwnd: null_mut(), message: 0, wparam: 0, lparam: 0, time: 0, point: [0; 2], private: 0 }
    }
}
#[repr(C)]
struct KeyboardData { vk: u32, scan: u32, flags: u32, time: u32, extra: usize }
#[repr(C)]
struct MouseData { point: [i32; 2], data: u32, flags: u32, time: u32, extra: usize }

#[link(name = "user32")]
unsafe extern "system" {
    fn SetWindowsHookExW(kind: i32, callback: HookProc, module: Handle, thread: u32) -> Handle;
    fn UnhookWindowsHookEx(hook: Handle) -> i32;
    fn CallNextHookEx(hook: Handle, code: i32, message: usize, data: isize) -> isize;
    fn GetMessageW(message: *mut Message, hwnd: Handle, min: u32, max: u32) -> i32;
    fn PeekMessageW(message: *mut Message, hwnd: Handle, min: u32, max: u32, remove: u32) -> i32;
    fn PostThreadMessageW(thread: u32, message: u32, wparam: usize, lparam: isize) -> i32;
}
#[link(name = "kernel32")]
unsafe extern "system" {
    fn GetModuleHandleW(name: *const u16) -> Handle;
    fn GetCurrentThreadId() -> u32;
}

#[derive(Default)]
struct Decoder { escape_down: bool }

impl Decoder {
    fn keyboard(&mut self, message: usize, vk: u32, tag: i64, t: f64) -> Option<UserEvent> {
        if tag == EVENT_TAG { return None; }
        let down = matches!(message, 0x0100 | 0x0104); // KEYDOWN / SYSKEYDOWN
        let up = matches!(message, 0x0101 | 0x0105);
        if !down && !up { return None; }
        if vk == 0x1b {
            let was_down = self.escape_down;
            self.escape_down = down;
            if down && was_down { return None; } // one long press is not two Escs
        }
        Some(UserEvent { kind: if down { UserEventKind::KeyDown { escape: vk == 0x1b } } else { UserEventKind::KeyUp }, tag, t })
    }
    fn mouse(message: usize, tag: i64, t: f64) -> Option<UserEvent> {
        if tag == EVENT_TAG { return None; }
        let kind = match message {
            0x0200 => UserEventKind::MouseMove,
            0x0201 | 0x0204 | 0x0207 | 0x020b => UserEventKind::MouseDown,
            0x0202 | 0x0205 | 0x0208 | 0x020c => UserEventKind::MouseUp,
            0x020a | 0x020e => UserEventKind::Scroll,
            _ => return None,
        };
        Some(UserEvent { kind, tag, t })
    }
}

struct State {
    events: VecDeque<UserEvent>,
    arbiter: InputArbiter,
    busy: bool,
    held: bool,
    interrupted: bool,
    alive: bool,
    closing: bool,
    failure: Option<String>,
}

pub(crate) struct InputControl { state: Mutex<State>, changed: Condvar }

impl InputControl {
    fn new() -> Self {
        Self { state: Mutex::new(State { events: VecDeque::new(), arbiter: InputArbiter::new(), busy: false, held: false, interrupted: false, alive: false, closing: false, failure: None }), changed: Condvar::new() }
    }
    fn observe(&self, event: UserEvent) {
        let mut state = self.state.lock().unwrap();
        let busy = state.busy || state.held;
        match state.arbiter.observe(event, busy) {
            Decision::Ignore => {}
            Decision::Interrupt | Decision::KillAll => { state.interrupted = true; self.changed.notify_all(); }
        }
        if state.events.len() >= 512 {
            state.failure = Some("Windows input monitor queue overflow".into());
            state.interrupted = true;
            self.changed.notify_all();
        } else {
            state.events.push_back(event);
        }
    }
    fn status(state: &State) -> Result<(), String> {
        if let Some(error) = &state.failure { return Err(error.clone()); }
        if !state.alive { return Err("Windows input monitor is not running".into()); }
        if state.arbiter.kill.stopped() { return Err("stopped by the user (Esc twice)".into()); }
        if state.interrupted { return Err("interrupted_by_user".into()); }
        Ok(())
    }
    pub(crate) fn check(&self) -> Result<(), String> { Self::status(&self.state.lock().unwrap()) }
    pub(crate) fn wait(&self, duration: Duration) -> Result<(), String> {
        let state = self.state.lock().unwrap();
        Self::status(&state)?;
        let (state, _) = self.changed.wait_timeout_while(state, duration, |s| Self::status(s).is_ok()).unwrap();
        Self::status(&state)
    }
    pub(crate) fn set_busy(&self, busy: bool) {
        let mut state = self.state.lock().unwrap();
        if busy && !state.busy { state.interrupted = false; }
        state.busy = busy;
    }
    pub(crate) fn set_held(&self, held: bool) { self.state.lock().unwrap().held = held; }
    fn events(&self) -> Result<Vec<UserEvent>, String> {
        let mut state = self.state.lock().unwrap();
        if let Some(error) = &state.failure { return Err(error.clone()); }
        if !state.alive { return Err("Windows input monitor is not running".into()); }
        Ok(state.events.drain(..).collect())
    }
    fn finish(&self, error: Option<String>) {
        let mut state = self.state.lock().unwrap();
        state.alive = false;
        if !state.closing { state.failure = Some(error.unwrap_or_else(|| "Windows input monitor stopped unexpectedly".into())); }
        self.changed.notify_all();
    }
}

struct HookState { control: Arc<InputControl>, decoder: Decoder, started: Instant }
thread_local! { static HOOK_STATE: RefCell<Option<HookState>> = const { RefCell::new(None) }; }

unsafe extern "system" fn keyboard(code: i32, message: usize, data: isize) -> isize {
    if code >= 0 && data != 0 {
        let key = unsafe { &*(data as *const KeyboardData) };
        HOOK_STATE.with(|slot| {
            if let Some(state) = slot.borrow_mut().as_mut() {
                if let Some(event) = state.decoder.keyboard(message, key.vk, key.extra as i64, state.started.elapsed().as_secs_f64()) { state.control.observe(event); }
            }
        });
    }
    unsafe { CallNextHookEx(null_mut(), code, message, data) }
}
unsafe extern "system" fn mouse(code: i32, message: usize, data: isize) -> isize {
    if code >= 0 && data != 0 {
        let input = unsafe { &*(data as *const MouseData) };
        HOOK_STATE.with(|slot| {
            if let Some(state) = slot.borrow().as_ref() {
                if let Some(event) = Decoder::mouse(message, input.extra as i64, state.started.elapsed().as_secs_f64()) { state.control.observe(event); }
            }
        });
    }
    unsafe { CallNextHookEx(null_mut(), code, message, data) }
}

pub struct InputMonitor { pub(crate) control: Arc<InputControl>, thread: Option<JoinHandle<()>>, thread_id: u32 }

impl InputMonitor {
    pub fn start() -> Result<Self, String> {
        let control = Arc::new(InputControl::new());
        let observed = control.clone();
        let (ready, result) = mpsc::sync_channel(1);
        let thread = thread::Builder::new().name("freefall-user-input".into()).spawn(move || {
            let result = std::panic::catch_unwind(|| unsafe {
                let mut message = Message::default();
                PeekMessageW(&mut message, null_mut(), 0, 0, 0); // create the message queue before publishing its id
                let module = GetModuleHandleW(std::ptr::null());
                HOOK_STATE.with(|slot| *slot.borrow_mut() = Some(HookState { control: observed.clone(), decoder: Decoder::default(), started: Instant::now() }));
                let key_hook = SetWindowsHookExW(13, keyboard, module, 0);
                if key_hook.is_null() {
                    let _ = ready.send(Err(format!("keyboard hook: {}", std::io::Error::last_os_error())));
                    return;
                }
                let mouse_hook = SetWindowsHookExW(14, mouse, module, 0);
                if mouse_hook.is_null() {
                    let error = format!("mouse hook: {}", std::io::Error::last_os_error());
                    UnhookWindowsHookEx(key_hook);
                    let _ = ready.send(Err(error));
                    return;
                }
                observed.state.lock().unwrap().alive = true;
                let _ = ready.send(Ok(GetCurrentThreadId()));
                loop {
                    let status = GetMessageW(&mut message, null_mut(), 0, 0);
                    if status <= 0 {
                        if status < 0 { observed.finish(Some(format!("input message pump: {}", std::io::Error::last_os_error()))); }
                        break;
                    }
                }
                UnhookWindowsHookEx(mouse_hook);
                UnhookWindowsHookEx(key_hook);
                HOOK_STATE.with(|slot| *slot.borrow_mut() = None);
            });
            observed.finish(result.err().map(|_| "Windows input monitor panicked".into()));
        }).map_err(|e| e.to_string())?;
        match result.recv().map_err(|_| "Windows input monitor failed to start")? {
            Ok(thread_id) => Ok(Self { control, thread: Some(thread), thread_id }),
            Err(error) => { let _ = thread.join(); Err(error) }
        }
    }
    pub fn running(&self) -> bool {
        let state = self.control.state.lock().unwrap();
        state.alive && state.failure.is_none()
    }
    pub fn events(&self) -> Result<Vec<UserEvent>, String> { self.control.events() }
}

impl Drop for InputMonitor {
    fn drop(&mut self) {
        self.control.state.lock().unwrap().closing = true;
        unsafe { PostThreadMessageW(self.thread_id, 0x0012, 0, 0); } // WM_QUIT
        if let Some(thread) = self.thread.take() { let _ = thread.join(); }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn escape_autorepeat_and_agent_input_do_not_trigger_stop() {
        let mut decoder = Decoder::default();
        let control = InputControl::new();
        control.state.lock().unwrap().alive = true;
        assert!(decoder.keyboard(0x100, 0x1b, EVENT_TAG, 0.0).is_none());
        control.observe(decoder.keyboard(0x100, 0x1b, 0, 1.0).unwrap());
        assert!(decoder.keyboard(0x100, 0x1b, 0, 1.1).is_none());
        assert!(control.check().is_ok());
        control.observe(decoder.keyboard(0x101, 0x1b, 0, 1.2).unwrap());
        control.observe(decoder.keyboard(0x100, 0x1b, 0, 1.3).unwrap());
        assert!(control.check().unwrap_err().contains("Esc twice"));
        control.set_busy(true);
        assert!(control.check().is_err(), "a new batch cannot undo an emergency stop");
    }

    #[test]
    fn takeover_interrupts_wait_and_releases_are_needed_even_between_batches() {
        let control = Arc::new(InputControl::new());
        control.state.lock().unwrap().alive = true;
        control.set_held(true);
        let user = control.clone();
        let producer = thread::spawn(move || {
            thread::sleep(Duration::from_millis(20));
            user.observe(Decoder::mouse(0x201, 0, 1.0).unwrap());
        });
        let started = Instant::now();
        assert_eq!(control.wait(Duration::from_secs(3)).unwrap_err(), "interrupted_by_user");
        assert!(started.elapsed() < Duration::from_secs(1));
        producer.join().unwrap();
        assert!(Decoder::mouse(0x201, EVENT_TAG, 1.0).is_none());
    }

    #[test]
    fn real_low_level_hooks_install_pump_and_uninstall() {
        let monitor = InputMonitor::start().expect("install real Windows input hooks");
        assert!(monitor.running());
        monitor.events().unwrap();
        drop(monitor);
    }
}
