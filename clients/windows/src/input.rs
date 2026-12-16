//! Windows SendInput implementation for the shared session protocol.
//!
//! Only Drive mode posts system input. Background mode uses the UI Automation
//! backend; pixel input in that mode is refused so it cannot move the pointer
//! or escape the bound target.

use std::mem::size_of;
use std::ffi::c_void;
use std::thread;
use std::time::Duration;

use freefall_client_core::backend::Input;
use freefall_client_core::plan::PlannedEvent;
use freefall_client_core::privacy::{ProcessProbe, TargetBinding};
use freefall_client_core::protocol::Mode;
use freefall_client_core::safety::EVENT_TAG;

use crate::keys::{self, Record, VirtualScreen};
use crate::proc::WinProbe;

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
    // SM_X/YVIRTUALSCREEN and SM_CX/CYVIRTUALSCREEN.
    let screen = unsafe { [GetSystemMetrics(76), GetSystemMetrics(77), GetSystemMetrics(78), GetSystemMetrics(79)] };
    if screen[2] <= 0 || screen[3] <= 0 {
        return Err("Windows reports no interactive virtual desktop".into());
    }
    Ok(screen)
}

fn user_holds_modifier() -> bool {
    keys::MODIFIER_VKS
        .iter()
        .any(|vk| unsafe { GetAsyncKeyState(i32::from(*vk)) } as u16 & 0x8000 != 0)
}

fn verify_target(target: Option<TargetBinding>) -> Result<(), String> {
    if let Some(binding) = target
        && WinProbe.start_time(binding.pid) != Some(binding.start_time)
    {
        return Err("stale_target".into());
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

pub struct WindowsInput;

impl Input for WindowsInput {
    fn name(&self) -> &'static str {
        "send-input"
    }

    fn post(
        &mut self,
        events: &[PlannedEvent],
        mode: Mode,
        target: Option<TargetBinding>,
    ) -> Result<&'static str, String> {
        if events.iter().all(|e| matches!(e, PlannedEvent::Sleep { .. })) {
            for event in events {
                if let PlannedEvent::Sleep { ms } = event {
                    thread::sleep(Duration::from_millis(*ms));
                }
            }
            return Ok("noop");
        }
        if mode == Mode::Background {
            return Err("background pixel input is unavailable; use a numbered UI Automation element".into());
        }
        if mode != Mode::Drive {
            return Err("Windows input is available only in Drive mode".into());
        }
        let records = keys::records_with_layout(events, virtual_screen()?, |ch| layout_key(ch, target))?;
        let mut batch = Vec::new();
        let mut injected = false;
        for record in records {
            match record {
                Record::Sleep { ms } => {
                    if !batch.is_empty() {
                        send_batch(&batch, target)?;
                        batch.clear();
                        injected = true;
                    }
                    thread::sleep(Duration::from_millis(ms));
                }
                input => batch.push(native(&input).expect("non-sleep records map to SendInput")),
            }
        }
        if !batch.is_empty() {
            send_batch(&batch, target)?;
            injected = true;
        }
        if !injected {
            return Ok("noop");
        }
        Ok("send-input")
    }
}

fn send_batch(inputs: &[NativeInput], target: Option<TargetBinding>) -> Result<(), String> {
    verify_target(target)?;
    if user_holds_modifier() {
        return Err("user modifier is held; input was not sent".into());
    }
    let count = u32::try_from(inputs.len()).map_err(|_| "too many input records")?;
    let sent = unsafe { SendInput(count, inputs.as_ptr(), size_of::<NativeInput>() as i32) };
    if sent as usize != inputs.len() {
        return Err(format!("SendInput accepted {sent} of {} input records", inputs.len()));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use freefall_client_core::plan::PlannedEvent;
    use freefall_client_core::lines::Button;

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
        let mut input = WindowsInput;
        let result = input.post(
            &[PlannedEvent::MouseDown { button: Button::Left }],
            Mode::Background,
            None,
        );
        assert!(result.unwrap_err().contains("background pixel input is unavailable"));
    }
}
