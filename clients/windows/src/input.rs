//! Windows SendInput implementation for the shared session protocol.
//!
//! Only Drive mode posts system input. Background mode uses the UI Automation
//! backend; pixel input in that mode is refused so it cannot move the pointer
//! or escape the bound target.

use std::ffi::c_void;
use std::mem::size_of;
use std::time::Duration;

use freefall_client_core::backend::Input;
use freefall_client_core::plan::PlannedEvent;
use freefall_client_core::privacy::{ProcessProbe, TargetBinding};
use freefall_client_core::protocol::Mode;
use freefall_client_core::safety::{EVENT_TAG, UserEvent};

use crate::keys::{self, Record, VirtualScreen};
use crate::proc::WinProbe;
use crate::monitor::{InputControl, InputMonitor};

const INPUT_MOUSE: u32 = 0;
const INPUT_KEYBOARD: u32 = 1;
type Hwnd = *mut c_void;
type Hkl = *mut c_void;

#[repr(C)]
#[derive(Clone, Copy, Default)]
struct MouseInput {
    dx: i32,
    dy: i32,
    data: u32,
    flags: u32,
    time: u32,
    extra_info: usize,
}

#[repr(C)]
#[derive(Clone, Copy, Default)]
struct KeyboardInput {
    vk: u16,
    scan: u16,
    flags: u32,
    time: u32,
    extra_info: usize,
}

#[repr(C)]
#[derive(Clone, Copy)]
union InputData {
    mouse: MouseInput,
    keyboard: KeyboardInput,
    alignment: usize,
}

#[repr(C)]
#[derive(Clone, Copy)]
struct NativeInput {
    kind: u32,
    data: InputData,
}

#[link(name = "user32")]
unsafe extern "system" {
    fn SendInput(count: u32, inputs: *const NativeInput, size: i32) -> u32;
    fn GetAsyncKeyState(key: i32) -> i16;
    fn GetSystemMetrics(index: i32) -> i32;
    fn GetForegroundWindow() -> Hwnd;
    fn GetWindowThreadProcessId(hwnd: Hwnd, pid: *mut u32) -> u32;
    fn GetKeyboardLayout(thread_id: u32) -> Hkl;
    fn VkKeyScanExW(ch: u16, layout: Hkl) -> i16;
}

fn virtual_screen() -> Result<VirtualScreen, String> {
    crate::wnd::dpi_aware();
    // SM_X/YVIRTUALSCREEN and SM_CX/CYVIRTUALSCREEN.
    let screen = unsafe { [GetSystemMetrics(76), GetSystemMetrics(77), GetSystemMetrics(78), GetSystemMetrics(79)] };
    if screen[2] <= 0 || screen[3] <= 0 {
        return Err("Windows reports no interactive virtual desktop".into());
    }
    Ok(screen)
}

fn user_holds_modifier(releases: &[Record]) -> bool {
    keys::MODIFIER_VKS
        .iter()
        .any(|vk| {
            let agent_holds = releases.iter().any(|record| {
                let Record::Key { vk: held, .. } = record else { return false };
                match *vk {
                    0x10 => [0x10, 0xA0, 0xA1].contains(held),
                    0x11 => [0x11, 0xA2, 0xA3].contains(held),
                    0x12 => [0x12, 0xA4, 0xA5].contains(held),
                    other => *held == other,
                }
            });
            !agent_holds && unsafe { GetAsyncKeyState(i32::from(*vk)) } as u16 & 0x8000 != 0
        })
}

fn track_sent(releases: &mut Vec<Record>, record: &Record) {
    let (release, down) = match record {
        Record::Key { vk, scan, flags } => (
            Record::Key { vk: *vk, scan: *scan, flags: *flags | keys::KEYEVENTF_KEYUP },
            flags & keys::KEYEVENTF_KEYUP == 0,
        ),
        Record::Mouse { flags, .. } => {
            let (up, down) = match *flags {
                0x0002 => (0x0004, true),
                0x0004 => (0x0004, false),
                0x0008 => (0x0010, true),
                0x0010 => (0x0010, false),
                0x0020 => (0x0040, true),
                0x0040 => (0x0040, false),
                _ => return,
            };
            (Record::Mouse { dx: 0, dy: 0, data: 0, flags: up }, down)
        }
        Record::Sleep { .. } => return,
    };
    releases.retain(|held| *held != release);
    if down {
        releases.push(release);
    }
}

fn verify_target(target: Option<TargetBinding>) -> Result<(), String> {
    if let Some(binding) = target {
        if WinProbe.start_time(binding.pid) != Some(binding.start_time) {
            return Err("stale_target".into());
        }
        let foreground = unsafe { GetForegroundWindow() };
        let mut pid = 0;
        unsafe { GetWindowThreadProcessId(foreground, &mut pid); }
        if pid != binding.pid && !crate::wnd::list().iter().any(|w| w.hwnd == foreground as isize && w.info.owner == binding) {
            return Err("private target is not the foreground window".into());
        }
    }
    Ok(())
}

fn layout_key(ch: char, target: Option<TargetBinding>) -> Result<u16, String> {
    let hwnd = unsafe { GetForegroundWindow() };
    if hwnd.is_null() {
        return Err("no foreground window has a keyboard layout".into());
    }
    let mut pid = 0u32;
    let thread_id = unsafe { GetWindowThreadProcessId(hwnd, &mut pid) };
    if thread_id == 0 {
        return Err("could not read the foreground window's keyboard layout".into());
    }
    if let Some(binding) = target {
        if pid != binding.pid {
            return Err("target is not the foreground window".into());
        }
        if WinProbe.start_time(pid) != Some(binding.start_time) {
            return Err("stale_target".into());
        }
    }
    let layout = unsafe { GetKeyboardLayout(thread_id) };
    if layout.is_null() {
        return Err("could not read the foreground window's keyboard layout".into());
    }
    let unit = u16::try_from(ch as u32).map_err(|_| format!("key {ch:?} is not supported by the active keyboard layout"))?;
    let mapped = unsafe { VkKeyScanExW(unit, layout) };
    if mapped == -1 {
        return Err(format!("key {ch:?} is not supported by the active keyboard layout"));
    }
    let mapped = mapped as u16;
    if mapped >> 8 != 0 {
        return Err(format!("key {ch:?} needs extra keyboard modifiers"));
    }
    Ok(mapped & 0x00FF)
}

fn native(record: &Record) -> Option<NativeInput> {
    let tag = EVENT_TAG as usize;
    match record {
        Record::Mouse { dx, dy, data, flags } => Some(NativeInput {
            kind: INPUT_MOUSE,
            data: InputData {
                mouse: MouseInput { dx: *dx, dy: *dy, data: *data as u32, flags: *flags, time: 0, extra_info: tag },
            },
        }),
        Record::Key { vk, scan, flags } => Some(NativeInput {
            kind: INPUT_KEYBOARD,
            data: InputData { keyboard: KeyboardInput { vk: *vk, scan: *scan, flags: *flags, time: 0, extra_info: tag } },
        }),
        Record::Sleep { .. } => None,
    }
}

#[derive(Default)]
pub struct WindowsInput {
    held: Vec<Record>,
    monitor: Option<InputMonitor>,
    released: Vec<String>,
}

impl WindowsInput {
    pub fn monitored() -> Result<Self, String> {
        Ok(Self { held: Vec::new(), monitor: Some(InputMonitor::start()?), released: Vec::new() })
    }

    fn held_names(&self) -> Vec<String> {
        self.held.iter().map(|record| match record {
            Record::Key { vk, scan, .. } => format!("key:{vk:02x}:{scan:04x}"),
            Record::Mouse { flags, .. } => format!("mouse:{flags:04x}"),
            Record::Sleep { .. } => unreachable!(),
        }).collect()
    }

    fn release_held(&mut self) -> Result<(), String> {
        let pending: Vec<Record> = self.held.iter().rev().cloned().collect();
        if pending.is_empty() {
            return Ok(());
        }
        let inputs: Vec<_> = pending.iter().filter_map(native).collect();
        let sent = unsafe { SendInput(inputs.len() as u32, inputs.as_ptr(), size_of::<NativeInput>() as i32) };
        for record in pending.iter().take(sent as usize) {
            track_sent(&mut self.held, record);
        }
        if let Some(monitor) = &self.monitor { monitor.control.set_held(!self.held.is_empty()); }
        if sent as usize != inputs.len() {
            return Err(format!("SendInput released {sent} of {} held input records", inputs.len()));
        }
        Ok(())
    }
}

impl Drop for WindowsInput {
    fn drop(&mut self) {
        let _ = self.release_held();
    }
}

impl Input for WindowsInput {
    fn name(&self) -> &'static str {
        "send-input"
    }

    fn monitoring(&self) -> bool { self.monitor.as_ref().is_some_and(InputMonitor::running) }
    fn user_events(&mut self) -> Result<Vec<UserEvent>, String> {
        self.monitor.as_ref().ok_or("Windows input monitor is not installed")?.events()
    }
    fn set_busy(&mut self, busy: bool) {
        if let Some(monitor) = &self.monitor { monitor.control.set_busy(busy); }
    }
    fn has_held(&self) -> bool { !self.held.is_empty() }
    fn release_all(&mut self) -> Result<Vec<String>, String> {
        let held = self.held_names();
        self.release_held()?;
        let mut released = std::mem::take(&mut self.released);
        released.extend(held);
        Ok(released)
    }

    fn post(
        &mut self,
        events: &[PlannedEvent],
        mode: Mode,
        target: Option<TargetBinding>,
    ) -> Result<&'static str, String> {
        if mode == Mode::Background {
            let _ = self.release_held();
            return Err("background pixel input is unavailable; use a numbered UI Automation element".into());
        }
        if mode != Mode::Drive {
            let _ = self.release_held();
            return Err("Windows input is available only in Drive mode".into());
        }
        let result: Result<&'static str, String> = (|| {
            let control = self.monitor.as_ref().ok_or("Drive needs a running Windows input monitor")?.control.clone();
            control.check()?;
            let records = keys::records_with_layout(events, virtual_screen()?, |ch| layout_key(ch, target))?;
            let mut batch = Vec::new();
            let mut injected = false;
            for record in records {
                match record {
                    Record::Sleep { ms } => {
                        if !batch.is_empty() {
                            send_batch(&batch, target, &mut self.held, &control)?;
                            batch.clear();
                            injected = true;
                        }
                        control.wait(Duration::from_millis(ms))?;
                    }
                    input => {
                        batch.push(input);
                        if batch.len() >= 16 {
                            send_batch(&batch, target, &mut self.held, &control)?;
                            batch.clear();
                            injected = true;
                            std::thread::yield_now();
                        }
                    }
                }
            }
            if !batch.is_empty() {
                send_batch(&batch, target, &mut self.held, &control)?;
                injected = true;
            }
            Ok(if injected { "send-input" } else { "noop" })
        })();
        if result.is_err() {
            let held = self.held_names();
            if self.release_held().is_ok() { self.released.extend(held); }
        }
        result
    }
}

fn send_batch(records: &[Record], target: Option<TargetBinding>, held: &mut Vec<Record>, control: &InputControl) -> Result<(), String> {
    control.check()?;
    verify_target(target)?;
    if user_holds_modifier(held) {
        return Err("user modifier is held; input was not sent".into());
    }
    let count = u32::try_from(records.len()).map_err(|_| "too many input records")?;
    let inputs: Vec<_> = records
        .iter()
        .map(|record| native(record).ok_or("unexpected sleep in an input batch"))
        .collect::<Result<_, _>>()?;
    let sent = unsafe { SendInput(count, inputs.as_ptr(), size_of::<NativeInput>() as i32) };
    for record in records.iter().take(sent as usize) {
        track_sent(held, record);
    }
    control.set_held(!held.is_empty());
    if sent as usize != inputs.len() {
        return Err(format!("SendInput accepted {sent} of {} input records", inputs.len()));
    }
    control.check()
}

#[cfg(test)]
mod tests {
    use super::*;
    use freefall_client_core::plan::PlannedEvent;
    use freefall_client_core::lines::Button;

    #[test]
    fn tracks_only_injected_downs_for_cleanup_after_partial_delivery() {
        let mut releases = Vec::new();
        let control = Record::Key { vk: 0xA2, scan: 0, flags: 0 };
        track_sent(&mut releases, &control);
        track_sent(&mut releases, &control);
        track_sent(&mut releases, &Record::Mouse { dx: 0, dy: 0, data: 0, flags: 0x0002 });
        assert_eq!(releases.len(), 2);
        track_sent(&mut releases, &Record::Key { vk: 0xA2, scan: 0, flags: keys::KEYEVENTF_KEYUP });
        assert_eq!(releases, vec![Record::Mouse { dx: 0, dy: 0, data: 0, flags: 0x0004 }]);
        track_sent(&mut releases, &Record::Mouse { dx: 0, dy: 0, data: 0, flags: 0x0004 });
        assert!(releases.is_empty());
    }

    #[test]
    fn native_input_matches_the_windows_pointer_width_abi() {
        #[cfg(target_pointer_width = "64")]
        assert_eq!(size_of::<NativeInput>(), 40);
        #[cfg(target_pointer_width = "32")]
        assert_eq!(size_of::<NativeInput>(), 28);
    }

    #[test]
    fn native_records_carry_the_shared_agent_event_tag() {
        let input = native(&Record::Mouse { dx: 12, dy: 34, data: 0, flags: 0xC001 }).unwrap();
        let mouse = unsafe { input.data.mouse };
        assert_eq!((mouse.dx, mouse.dy, mouse.flags), (12, 34, 0xC001));
        assert_eq!(mouse.extra_info as i64, EVENT_TAG);

        let key = native(&Record::Key { vk: 0x41, scan: 0, flags: 0 }).unwrap();
        assert_eq!(unsafe { key.data.keyboard }.extra_info as i64, EVENT_TAG);
        assert!(native(&Record::Sleep { ms: 2 }).is_none());
    }

    #[test]
    fn background_pixel_actions_are_refused_before_sendinput() {
        let mut input = WindowsInput::default();
        let result = input.post(
            &[PlannedEvent::MouseDown { button: Button::Left }],
            Mode::Background,
            None,
        );
        assert!(result.unwrap_err().contains("background pixel input is unavailable"));
    }
}
