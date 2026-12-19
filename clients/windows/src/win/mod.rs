//! The real Windows backends. Compiled on Windows only; every decision they
//! make lives in the OS-neutral modules next to this one, tested on any OS.

pub mod ax;
pub mod capture;
pub mod input;
pub mod jpeg;
pub mod monitor;
pub mod probe;

use std::{marker::PhantomData, rc::Rc};

use freefall_client_core::backend::Backends;
use freefall_client_core::privacy::TargetBinding;
use windows::Win32::System::Com::{COINIT_MULTITHREADED, CoInitializeEx, CoUninitialize};
use windows::Win32::UI::HiDpi::{DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2, SetProcessDpiAwarenessContext};

use crate::winlist;

/// Keeps the current thread's COM apartment initialized until dropped.
///
/// The `Rc` marker prevents this guard from being sent to another thread.
#[must_use = "keep the COM apartment alive while using COM on this thread"]
pub struct ComApartment {
    _thread_bound: PhantomData<Rc<()>>,
}

impl Drop for ComApartment {
    fn drop(&mut self) {
        // SAFETY: this guard is created only after successful initialization
        // and cannot be sent to another thread.
        unsafe { CoUninitialize() };
    }
}

/// Sets process-wide DPI awareness and initializes an MTA COM apartment
/// on the calling thread. Keep the returned guard alive while using COM.
pub fn init() -> Result<ComApartment, String> {
    // SAFETY: process-wide setting, called before any window or COM object.
    unsafe {
        // Fails when already set (by a manifest): fine either way.
        let _ = SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    }
    initialize_com()
}

/// Initialize COM on the calling thread and retain its lifetime in a guard.
fn initialize_com() -> Result<ComApartment, String> {
    // SAFETY: CoInitializeEx initializes the current thread's COM apartment.
    let hr = unsafe { CoInitializeEx(None, COINIT_MULTITHREADED) };
    if hr.is_err() {
        return Err(format!("COM: {}", windows::core::Error::from(hr)));
    }
    Ok(ComApartment {
        _thread_bound: PhantomData,
    })
}

/// The app instance for `--private NAME`: the process of the topmost visible
/// window whose executable is NAME.exe (a Store app's through its frame).
/// When none matches, the error lists the windows that were considered.
pub fn find_target(name: &str) -> Result<TargetBinding, String> {
    winlist::find_target_in(
        &probe::raw_windows(),
        name,
        &probe::memo_start_time(),
        &probe::image_path,
        &probe::title,
    )
}

/// Capture, UI Automation, input and the process probe. `target` is the
/// bound instance in Private mode; None for full screen.
pub fn backends(target: Option<TargetBinding>, background: bool) -> Result<Backends, String> {
    Ok(Backends {
        capture: Box::new(capture::WinCapture::new(target)?),
        ax: Box::new(ax::WinAx::new(background)?),
        input: Box::new(input::WinInput::default()),
        probe: Box::new(probe::WinProbe),
    })
}

#[cfg(test)]
mod tests {
    use super::initialize_com;
    use windows::Win32::System::Com::{APTTYPE, APTTYPE_MTA, APTTYPEQUALIFIER, CoGetApartmentType};

    fn current_apartment() -> windows::core::Result<i32> {
        let mut apartment_type = APTTYPE(0);
        let mut qualifier = APTTYPEQUALIFIER(0);

        // SAFETY: both pointers refer to valid writable output values.
        unsafe {
            CoGetApartmentType(&mut apartment_type, &mut qualifier)?;
        }
        Ok(apartment_type.0)
    }

    #[test]
    fn com_apartment_guards_balance_nested_initialization() {
        std::thread::spawn(|| {
            assert!(
                current_apartment().is_err(),
                "a fresh thread should not have initialized COM"
            );

            let first = initialize_com().expect("first COM initialization");
            assert_eq!(current_apartment().expect("COM should be initialized"), APTTYPE_MTA.0);

            // A second initialization on the same MTA thread returns S_FALSE.
            let second = initialize_com().expect("nested COM initialization");
            drop(second);

            assert_eq!(
                current_apartment().expect("first guard should keep COM initialized"),
                APTTYPE_MTA.0
            );

            drop(first);
            assert!(
                current_apartment().is_err(),
                "dropping the final guard should uninitialize COM"
            );
        })
        .join()
        .expect("COM lifecycle test thread panicked");
    }
}
