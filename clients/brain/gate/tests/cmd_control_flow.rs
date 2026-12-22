//! cmd.exe runs commands after for ... do and if, outside the hard-deny match.

use freefall_gate::windows_deny_text;

#[test]
fn cmd_control_flow_commands_are_denied() {
    for t in [
        r"cmd /c for %f in (C:\x\*) do del %f",
        r"cmd /c for /r C:\x %f in (*) do del %f",
        r"cmd /c for %f in (C:\x\*) do @del %f",
        r"cmd /c if exist C:\x del C:\x",
        r"cmd /c if exist C:\x rmdir /s /q C:\x",
        r"cmd.exe /c for %f in (C:\x\*) do del %f",
        r"for %f in (C:\x\*) do del /s /q %f",
        r"for /r C:\x %f in (*) do del %f",
        r"for %f in (C:\x\*) do @del %f",
        r"if exist C:\x del /s /q C:\x",
        r"echo hi & for %f in (C:\x\*) do del %f",
    ] {
        assert!(windows_deny_text(t), "{t}");
    }
}

#[test]
fn cmd_control_flow_safe_commands_are_allowed() {
    for t in [
        r"cmd /c for %f in (C:\x\*) do echo %f",
        r"cmd /c for %f in (C:\x\*) do type %f",
        r"cmd /c if exist C:\x dir C:\x",
        r"cmd /c if exist C:\x echo yes",
        r"for %f in (C:\x\*) do echo %f",
        r"if exist C:\x dir C:\x",
        r"echo hi & for %f in (C:\x\*) do echo %f",
        "if you delete the file, keep a backup",
    ] {
        assert!(!windows_deny_text(t), "{t}");
    }
}
