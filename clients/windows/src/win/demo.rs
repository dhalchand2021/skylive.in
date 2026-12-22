//! One local, fixed-purpose action. No model or screen content can supply text.
use super::{check_identity, input::WinInput, monitor, probe};
use freefall_client_core::{
    backend::Input,
    governance::{Decision, Policy},
    plan::PlannedEvent,
    protocol::Mode,
};
use std::{
    process::Command,
    thread::sleep,
    time::{Duration, Instant},
};
use windows::Win32::{
    System::Com::{CLSCTX_INPROC_SERVER, CoCreateInstance},
    UI::{Accessibility::*, WindowsAndMessaging::*},
};
use windows::core::w;
const TEXT: &str = "Hello, I am Freefall, your Windows AI assistant.";

#[allow(non_upper_case_globals)]
fn read_editor(ui: &IUIAutomation, pid: u32) -> Result<String, String> {
    // SAFETY: calling COM on the initialized thread. No password values are read.
    unsafe {
        let e = ui.GetFocusedElement().map_err(|_| "no focus")?;
        if e.CurrentProcessId().map_err(|_| "no owner")? as u32 != pid
            || e.CurrentIsPassword()
                .map_err(|_| "unknown field")?
                .as_bool()
            || !matches!(
                e.CurrentControlType().map_err(|_| "unknown control")?,
                UIA_DocumentControlTypeId | UIA_EditControlTypeId
            )
        {
            return Err("unsafe editor".into());
        }
        let text = e
            .GetCurrentPatternAs::<IUIAutomationTextPattern>(UIA_TextPatternId)
            .and_then(|p| p.DocumentRange())
            .and_then(|r| r.GetText(128))
            .map_err(|_| "editor cannot be verified")?;
        Ok(text.to_string().trim_end_matches(['\r', '\n']).to_string())
    }
}

pub fn run() -> Result<(), String> {
    super::require_standard_user()?;
    super::init()?;
    let policy = Policy::load()?;
    if policy.app("notepad") != Decision::Allow || policy.action("notepad_demo") != Decision::Allow
    {
        return Err("demo denied by policy".into());
    }
    if super::find_target("notepad").is_ok() {
        return Err("Close existing Notepad windows first.".into());
    }
    // SAFETY: synchronous native prompt with fixed static strings. Default is No.
    if unsafe {
        MessageBoxW(
            None,
            w!(
                "Open Notepad and type exactly this into an empty editor?\n\nHello, I am Freefall, your Windows AI assistant.\n\nNo saving or sending. Press Esc twice to stop."
            ),
            w!("Freefall · Local demo"),
            MB_YESNO | MB_DEFBUTTON2 | MB_ICONQUESTION,
        )
    } != IDYES
    {
        return Err("cancelled".into());
    }
    let hooks = monitor::Monitor::start()?;
    let start = Instant::now();
    let baseline = monitor::user_input_count();
    let check = || -> Result<(), String> {
        if baseline == u64::MAX
            || monitor::user_input_count() != baseline
            || hooks
                .drain()
                .iter()
                .any(|e| e.tag != freefall_client_core::safety::EVENT_TAG)
            || start.elapsed() >= Duration::from_secs(12)
        {
            return Err("input interrupted or deadline reached".into());
        }
        Ok(())
    };
    check()?;
    let _child = Command::new(r"C:\Windows\System32\notepad.exe")
        .spawn()
        .map_err(|_| "launch failed")?;
    // SAFETY: win::init initialized COM and GetForegroundWindow takes no pointers.
    let ui: IUIAutomation = unsafe { CoCreateInstance(&CUIAutomation, None, CLSCTX_INPROC_SERVER) }
        .map_err(|_| "UIA unavailable")?;
    let (bound, window) = loop {
        check()?;
        if let Ok(b) = super::find_target("notepad") {
            check_identity("notepad", b)?;
            let h = unsafe { GetForegroundWindow() };
            if probe::pid_of(h) == b.pid
                && let Ok(value) = read_editor(&ui, b.pid)
            {
                if !value.is_empty() {
                    return Err("editor is not empty".into());
                }
                break (b, h);
            }
        }
        sleep(Duration::from_millis(40));
    };
    let verify = || -> Result<(), String> {
        check()?;
        check_identity("notepad", bound)?;
        if unsafe { GetForegroundWindow() } != window || probe::pid_of(window) != bound.pid {
            return Err("focus changed".into());
        }
        Ok(())
    };
    if !read_editor(&ui, bound.pid)?.is_empty() {
        return Err("editor changed".into());
    }
    verify()?;
    let mut input = WinInput::default();
    let result = input.post(
        &[PlannedEvent::Unicode { text: TEXT.into() }],
        Mode::Drive,
        Some(bound),
    );
    input.release_all()?;
    result?;
    for _ in 0..=3 {
        verify()?;
        if read_editor(&ui, bound.pid)? == TEXT {
            verify()?;
            return Ok(());
        }
        sleep(Duration::from_millis(80));
    }
    Err("text mismatch; no automatic retyping".into())
}
