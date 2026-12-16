//! Opt-in desktop tests. FREEFALL_NATIVE_TESTS=1 creates a dedicated Win32
//! fixture, captures only its process, and sends input only while it is in
//! front. The original foreground window is restored on drop.
#![cfg(windows)]

use std::ffi::c_void;
use std::mem::size_of;
use std::ptr::{null, null_mut};
use std::sync::{Mutex, mpsc};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

use freefall_client_core::backend::{Accessibility, AxAction, Capture, Input};
use freefall_client_core::plan::PlannedEvent;
use freefall_client_core::privacy::{self, CaptureScope, ProcessProbe, TargetBinding};
use freefall_client_core::protocol::Mode;
use freefall_client_core::safety::{EVENT_TAG, InputArbiter, UserEventKind};
use freefall_windows::{capture::WindowsCapture, input::WindowsInput, proc::WinProbe, uia_win::UiaAccessibility, wnd};
use windows::Win32::UI::WindowsAndMessaging::MSG;

type Handle = *mut c_void;
#[repr(C)]
struct WindowClass {
    style: u32, procedure: unsafe extern "system" fn(Handle, u32, usize, isize) -> isize,
    class_extra: i32, window_extra: i32, instance: Handle, icon: Handle, cursor: Handle,
    background: Handle, menu: *const u16, name: *const u16,
}
#[link(name = "user32")]
unsafe extern "system" {
    fn RegisterClassW(class: *const WindowClass) -> u16;
    fn UnregisterClassW(class: *const u16, instance: Handle) -> i32;
    fn DefWindowProcW(hwnd: Handle, message: u32, wparam: usize, lparam: isize) -> isize;
    fn CreateWindowExW(ex: u32, class: *const u16, text: *const u16, style: u32, x: i32, y: i32, w: i32, h: i32, parent: Handle, menu: Handle, instance: Handle, param: *const c_void) -> Handle;
    fn DestroyWindow(hwnd: Handle) -> i32;
    fn GetMessageW(message: *mut MSG, hwnd: Handle, min: u32, max: u32) -> i32;
    fn TranslateMessage(message: *const MSG) -> i32;
    fn DispatchMessageW(message: *const MSG) -> isize;
    fn PeekMessageW(message: *mut MSG, hwnd: Handle, min: u32, max: u32, remove: u32) -> i32;
    fn PostThreadMessageW(thread: u32, message: u32, wparam: usize, lparam: isize) -> i32;
    fn GetForegroundWindow() -> Handle;
    fn SetForegroundWindow(hwnd: Handle) -> i32;
    fn GetWindowThreadProcessId(hwnd: Handle, pid: *mut u32) -> u32;
    fn AttachThreadInput(first: u32, second: u32, attach: i32) -> i32;
    fn GetAsyncKeyState(key: i32) -> i16;
    fn SendInput(count: u32, inputs: *const NativeInput, size: i32) -> u32;
}
#[link(name = "kernel32")]
unsafe extern "system" {
    fn GetModuleHandleW(name: *const u16) -> Handle;
    fn GetCurrentThreadId() -> u32;
}

fn wide(value: &str) -> Vec<u16> { value.encode_utf16().chain(Some(0)).collect() }
static DESKTOP_TEST: Mutex<()> = Mutex::new(());
static BUTTON_CLICKS: AtomicUsize = AtomicUsize::new(0);

unsafe extern "system" fn window_proc(hwnd: Handle, message: u32, wparam: usize, lparam: isize) -> isize {
    if message == 0x0111 && wparam == 1001 { BUTTON_CLICKS.fetch_add(1, Ordering::SeqCst); }
    unsafe { DefWindowProcW(hwnd, message, wparam, lparam) }
}

fn set_foreground(hwnd: Handle) {
    unsafe {
        let mut message = MSG::default();
        PeekMessageW(&mut message, null_mut(), 0, 0, 0);
        let current = GetCurrentThreadId();
        let foreground = GetWindowThreadProcessId(GetForegroundWindow(), null_mut());
        let target = GetWindowThreadProcessId(hwnd, null_mut());
        // Attach only for this focus operation; no foreground-lock or system
        // setting is changed, and the queues are detached before returning.
        let attached = foreground != 0 && foreground != current && AttachThreadInput(current, foreground, 1) != 0;
        let target_attached = target != 0 && target != current && target != foreground && AttachThreadInput(current, target, 1) != 0;
        SetForegroundWindow(hwnd);
        if target_attached { AttachThreadInput(current, target, 0); }
        if attached { AttachThreadInput(current, foreground, 0); }
    }
}

struct Fixture { hwnd: isize, thread_id: u32, original: isize, thread: Option<JoinHandle<()>> }
impl Fixture {
    fn new(origin: [f64; 2]) -> Self {
        let original = unsafe { GetForegroundWindow() } as isize;
        let (ready, result) = mpsc::sync_channel(1);
        let thread = thread::spawn(move || unsafe {
            wnd::dpi_aware();
            let instance = GetModuleHandleW(null());
            let class_name = wide(&format!("FreefallNativeFixture{}", GetCurrentThreadId()));
            let class = WindowClass { style: 0, procedure: window_proc, class_extra: 0, window_extra: 0, instance, icon: null_mut(), cursor: null_mut(), background: 6usize as Handle, menu: null(), name: class_name.as_ptr() };
            if RegisterClassW(&class) == 0 { let _ = ready.send(Err(std::io::Error::last_os_error().to_string())); return; }
            let hwnd = CreateWindowExW(0, class_name.as_ptr(), wide("Freefall Rust native test fixture").as_ptr(), 0x10CF0000, origin[0] as i32 + 40, origin[1] as i32 + 40, 360, 220, null_mut(), null_mut(), instance, null());
            if hwnd.is_null() { let _ = ready.send(Err(std::io::Error::last_os_error().to_string())); return; }
            let button = CreateWindowExW(0, wide("BUTTON").as_ptr(), wide("Fixture action").as_ptr(), 0x50010000, 20, 30, 160, 32, hwnd, 1001usize as Handle, instance, null());
            let field = CreateWindowExW(0, wide("EDIT").as_ptr(), wide("fixture text").as_ptr(), 0x50810080, 20, 80, 220, 28, hwnd, null_mut(), instance, null());
            if button.is_null() || field.is_null() { DestroyWindow(hwnd); let _ = ready.send(Err("create fixture controls".into())); return; }
            let _ = ready.send(Ok((hwnd as isize, GetCurrentThreadId())));
            let mut message = MSG::default();
            while GetMessageW(&mut message, null_mut(), 0, 0) > 0 { TranslateMessage(&message); DispatchMessageW(&message); }
            DestroyWindow(hwnd);
            UnregisterClassW(class_name.as_ptr(), instance);
        });
        let (hwnd, thread_id) = result.recv().unwrap().expect("create native fixture");
        Self { hwnd, thread_id, original, thread: Some(thread) }
    }
    fn focus(&self) {
        set_foreground(self.hwnd as Handle);
        println!("native fixture focus: pid={} hwnd={}", std::process::id(), self.hwnd);
        let wait = std::env::var("FREEFALL_NATIVE_FOCUS_WAIT_SECONDS").ok().and_then(|s| s.parse::<u64>().ok()).unwrap_or(3).min(45);
        let deadline = Instant::now() + Duration::from_secs(wait);
        while unsafe { GetForegroundWindow() } as isize != self.hwnd && Instant::now() < deadline {
            thread::sleep(Duration::from_millis(20));
            set_foreground(self.hwnd as Handle);
        }
        assert_eq!(unsafe { GetForegroundWindow() } as isize, self.hwnd, "native input is sent only to the foreground fixture");
    }
}
impl Drop for Fixture {
    fn drop(&mut self) {
        if self.original != 0 { set_foreground(self.original as Handle); }
        unsafe {
            PostThreadMessageW(self.thread_id, 0x0012, 0, 0);
        }
        if let Some(thread) = self.thread.take() { thread.join().unwrap(); }
    }
}

fn enabled() -> bool {
    let enabled = std::env::var("FREEFALL_NATIVE_TESTS").as_deref() == Ok("1");
    if !enabled { eprintln!("native desktop fixture skipped: set FREEFALL_NATIVE_TESTS=1"); }
    enabled
}

#[test]
fn real_private_capture_uia_actions_and_drive_takeover() {
    if !enabled() { return; }
    let _lock = DESKTOP_TEST.lock().unwrap();
    wnd::dpi_aware();
    let mut capture = WindowsCapture::new().unwrap();
    let display = capture.displays()[0].clone();
    let fixture = Fixture::new(display.origin);
    let binding = TargetBinding { pid: std::process::id(), start_time: WinProbe.start_time(std::process::id()).unwrap() };
    assert_eq!(capture.resolve_target(&binding.pid.to_string()).unwrap().0, binding);
    let scope = CaptureScope::Private { display: display.id, binding, name: "native-fixture".into() };
    let plan = privacy::plan_capture(&scope, capture.display_bounds(display.id).unwrap(), &capture.windows()).unwrap();
    let frame = capture.grab(display.id, &plan).expect("PrintWindow + private composition + GDI+ JPEG");
    assert_eq!(frame.owner, Some(binding));
    assert!(frame.width > 100 && frame.height > 100);
    assert!(frame.jpeg.starts_with(&[0xff, 0xd8, 0xff]));
    let mut ax = UiaAccessibility::new().unwrap();
    let tree = ax.tree(binding, plan.region, [frame.width, frame.height]).unwrap();
    assert!(!tree.is_empty(), "read the real fixture through UI Automation");
    let (elements, _) = privacy::element_table(&tree, binding, [frame.width, frame.height]);
    let button = elements.iter().find(|e| e.title.as_deref() == Some("Fixture action")).expect("fixture button in UIA");
    BUTTON_CLICKS.store(0, Ordering::SeqCst);
    assert_eq!(ax.act(binding, button, &AxAction::Press).unwrap(), "ax-press");
    let deadline = Instant::now() + Duration::from_secs(1);
    while BUTTON_CLICKS.load(Ordering::SeqCst) == 0 && Instant::now() < deadline { thread::sleep(Duration::from_millis(5)); }
    assert_eq!(BUTTON_CLICKS.load(Ordering::SeqCst), 1, "native UIA Invoke reached the fixture");
    let field = elements.iter().find(|e| e.role == "field").expect("fixture edit in UIA");
    assert_eq!(ax.act(binding, field, &AxAction::Insert("_checked".into())).unwrap(), "ax-value");
    let updated = ax.tree(binding, plan.region, [frame.width, frame.height]).unwrap();
    let (updated, _) = privacy::element_table(&updated, binding, [frame.width, frame.height]);
    assert!(updated.iter().any(|e| e.value.as_deref() == Some("fixture text_checked")), "native UIA SetValue was read back: {updated:?}");
    println!("native Private: owner={binding:?}, JPEG={} bytes, {}x{}, UIA={} elements", frame.jpeg.len(), frame.width, frame.height, elements.len());
    drive_takeover(&fixture, binding);
}

#[repr(C)]
#[derive(Clone, Copy, Default)]
struct KeyboardInput { vk: u16, scan: u16, flags: u32, time: u32, extra: usize }
#[repr(C)]
#[derive(Clone, Copy)]
union InputData { key: KeyboardInput, mouse_alignment: [usize; 4], mouse_payload: [u32; 6] }
#[repr(C)]
#[derive(Clone, Copy)]
struct NativeInput { kind: u32, data: InputData }

fn external_escape_twice() {
    // These records deliberately use a different tag, exercising the real
    // low-level hook's user-input path without a physical keyboard operator.
    let key = |up| NativeInput { kind: 1, data: InputData { key: KeyboardInput { vk: 0x1b, flags: if up { 2 } else { 0 }, extra: 0xF1_17_0E, ..Default::default() } } };
    let records = [key(false), key(true), key(false), key(true)];
    assert_eq!(unsafe { SendInput(4, records.as_ptr(), size_of::<NativeInput>() as i32) }, 4);
}

fn drive_takeover(fixture: &Fixture, binding: TargetBinding) {
    fixture.focus();
    assert_eq!(unsafe { GetAsyncKeyState(0x77) } as u16 & 0x8000, 0, "F8 must be up before the fixture test");
    let mut input = WindowsInput::monitored().unwrap();
    assert!(input.monitoring());
    input.set_busy(true);
    let hwnd = fixture.hwnd;
    let operator = thread::spawn(move || {
        thread::sleep(Duration::from_millis(60));
        assert_eq!(unsafe { GetForegroundWindow() } as isize, hwnd, "external test input stays on the fixture");
        external_escape_twice();
    });
    let start = Instant::now();
    let outcome = input.post(&[
        PlannedEvent::KeyDown { key: "f8".into() },
        PlannedEvent::Sleep { ms: 3000 },
        PlannedEvent::KeyUp { key: "f8".into() },
    ], Mode::Drive, Some(binding));
    operator.join().unwrap();
    assert!(outcome.is_err(), "user input must interrupt native delivery");
    assert!(start.elapsed() < Duration::from_secs(1), "native wait is preempted by the hooks");
    let mut arbiter = InputArbiter::new();
    let mut escapes = 0;
    let deadline = Instant::now() + Duration::from_secs(1);
    while escapes < 2 && Instant::now() < deadline {
        for event in input.user_events().unwrap() {
            assert_ne!(event.tag, EVENT_TAG, "the hook ignores agent input");
            if matches!(event.kind, UserEventKind::KeyDown { escape: true }) { escapes += 1; }
            arbiter.observe(event, true);
        }
        if escapes < 2 { thread::sleep(Duration::from_millis(5)); }
    }
    assert_eq!(escapes, 2);
    assert!(arbiter.kill.stopped());
    assert!(!input.has_held());
    assert!(!input.release_all().unwrap().is_empty(), "the session NACK can report keys already released by interrupted delivery");
    assert_eq!(unsafe { GetAsyncKeyState(0x77) } as u16 & 0x8000, 0, "the interrupted agent F8 hold is released");
    input.set_busy(false);
    input.set_busy(true);
    assert!(input.post(&[PlannedEvent::KeyDown { key: "f8".into() }], Mode::Drive, Some(binding)).is_err(), "double Esc stays latched across batches");
    println!("native Drive: external Esc presses={escapes}, wait interrupted in {:?}, F8 released, stop latched", start.elapsed());
}
