use freefall_gate::windows_deny_text;

#[test]
fn cmd_call_of_destructive_command_is_denied() {
    for t in [
        "call del /s /q C:\\tmp\\proof",
        "call rd /s /q C:\\tmp\\proof",
        "call erase C:\\tmp\\proof",
        "call format c: /q",
        "call reg delete HKCU\\Software\\X /f",
        "call vssadmin delete shadows /all /quiet",
        "cmd /c call del C:\\tmp\\proof",
        "cmd /K call rd /s /q C:\\tmp\\proof",
        "C:\\Windows\\System32\\cmd.exe /c call del C:\\tmp\\proof",
    ] {
        assert!(windows_deny_text(t), "{t}");
    }
}

#[test]
fn ordinary_cmd_call_is_allowed() {
    for t in [
        "call build.bat",
        "call :subroutine",
        "call echo hello",
        "call notepad C:\\tmp\\notes.txt",
        "call delete_me.bat",
    ] {
        assert!(!windows_deny_text(t), "{t}");
    }
}
