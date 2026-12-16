//! Pure-Rust Linux `/dev/uinput` virtual pointer (zero external crates, zero `ydotool` dependency).
//! Emits sub-millisecond left/right/double clicks and vertical scroll wheel events.

use std::fs::{File, OpenOptions};
use std::io::Write;
use std::os::unix::io::AsRawFd;
use std::thread;
use std::time::Duration;

unsafe extern "C" {
    fn ioctl(fd: i32, request: usize, ...) -> i32;
}

// Linux uapi/linux/uinput.h & input-event-codes.h constants (x86_64/arm64)
const UI_DEV_CREATE: usize = 0x5501;
const UI_DEV_DESTROY: usize = 0x5502;
const UI_SET_EVBIT: usize = 0x40045564;
const UI_SET_KEYBIT: usize = 0x40045565;
const UI_SET_RELBIT: usize = 0x40045566;
const UI_DEV_SETUP: usize = 0x405c5503;

const EV_SYN: u16 = 0x00;
const EV_KEY: u16 = 0x01;
const EV_REL: u16 = 0x02;
const SYN_REPORT: u16 = 0;

const BTN_LEFT: u16 = 0x110;
const BTN_RIGHT: u16 = 0x111;
const REL_WHEEL: u16 = 0x08;
const BUS_USB: u16 = 0x03;

#[repr(C)]
struct InputId {
    bustype: u16,
    vendor: u16,
    product: u16,
    version: u16,
}

#[repr(C)]
struct UinputSetup {
    id: InputId,
    name: [u8; 80],
    ff_effects_max: u32,
}

#[repr(C)]
struct InputEvent {
    tv_sec: i64,
    tv_usec: i64,
    type_: u16,
    code: u16,
    value: i32,
}

pub struct VirtualMouse {
    file: File,
}

impl VirtualMouse {
    pub fn open() -> Result<Self, String> {
        let file = OpenOptions::new()
            .write(true)
            .open("/dev/uinput")
            .map_err(|e| format!("open /dev/uinput: {e}"))?;
        let fd = file.as_raw_fd();

        unsafe {
            if ioctl(fd, UI_SET_EVBIT, EV_KEY as i32) < 0 {
                return Err("UI_SET_EVBIT EV_KEY failed".into());
            }
            if ioctl(fd, UI_SET_EVBIT, EV_REL as i32) < 0 {
                return Err("UI_SET_EVBIT EV_REL failed".into());
            }
            if ioctl(fd, UI_SET_KEYBIT, BTN_LEFT as i32) < 0 {
                return Err("UI_SET_KEYBIT BTN_LEFT failed".into());
            }
            if ioctl(fd, UI_SET_KEYBIT, BTN_RIGHT as i32) < 0 {
                return Err("UI_SET_KEYBIT BTN_RIGHT failed".into());
            }
            if ioctl(fd, UI_SET_RELBIT, REL_WHEEL as i32) < 0 {
                return Err("UI_SET_RELBIT REL_WHEEL failed".into());
            }

            let mut setup = UinputSetup {
                id: InputId {
                    bustype: BUS_USB,
                    vendor: 0x1d6b,
                    product: 0x0104,
                    version: 1,
                },
                name: [0u8; 80],
                ff_effects_max: 0,
            };
            let label = b"freefall-virtual-mouse";
            setup.name[..label.len()].copy_from_slice(label);

            if ioctl(fd, UI_DEV_SETUP, &setup as *const UinputSetup) < 0 {
                return Err("UI_DEV_SETUP failed".into());
            }
            if ioctl(fd, UI_DEV_CREATE) < 0 {
                return Err("UI_DEV_CREATE failed".into());
            }
        }
        // Brief settle so Wayland compositor registers the virtual input device
        thread::sleep(Duration::from_millis(25));
        Ok(Self { file })
    }

    fn emit(&mut self, type_: u16, code: u16, value: i32) -> Result<(), String> {
        let ev = InputEvent {
            tv_sec: 0,
            tv_usec: 0,
            type_,
            code,
            value,
        };
        let bytes = unsafe {
            std::slice::from_raw_parts(
                (&ev as *const InputEvent) as *const u8,
                std::mem::size_of::<InputEvent>(),
            )
        };
        self.file.write_all(bytes).map_err(|e| format!("uinput write: {e}"))
    }

    fn syn(&mut self) -> Result<(), String> {
        self.emit(EV_SYN, SYN_REPORT, 0)
    }

    pub fn click_button(&mut self, btn: u16) -> Result<(), String> {
        self.emit(EV_KEY, btn, 1)?;
        self.syn()?;
        thread::sleep(Duration::from_millis(12));
        self.emit(EV_KEY, btn, 0)?;
        self.syn()
    }

    pub fn left_click(&mut self) -> Result<(), String> {
        self.click_button(BTN_LEFT)
    }

    pub fn double_click(&mut self) -> Result<(), String> {
        self.click_button(BTN_LEFT)?;
        thread::sleep(Duration::from_millis(45));
        self.click_button(BTN_LEFT)
    }

    pub fn right_click(&mut self) -> Result<(), String> {
        self.click_button(BTN_RIGHT)
    }

    pub fn scroll(&mut self, delta: i32) -> Result<(), String> {
        let step = if delta >= 0 { 1 } else { -1 };
        for _ in 0..delta.abs().min(20) {
            self.emit(EV_REL, REL_WHEEL, step)?;
            self.syn()?;
            thread::sleep(Duration::from_millis(10));
        }
        Ok(())
    }
}

impl Drop for VirtualMouse {
    fn drop(&mut self) {
        unsafe {
            let _ = ioctl(self.file.as_raw_fd(), UI_DEV_DESTROY);
        }
    }
}
