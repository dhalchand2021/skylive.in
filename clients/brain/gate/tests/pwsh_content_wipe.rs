use freefall_gate::windows_deny_text;

#[test]
fn powershell_content_wipe_is_denied() {
    for t in [
        "Clear-Content C:\\tmp\\proof",
        "Clear-Content -Path C:\\tmp\\proof -Force",
        "clc C:\\tmp\\proof",
        "Clear-Item C:\\tmp\\proof",
        "cli C:\\tmp\\proof",
        "Set-Content C:\\tmp\\proof ''",
        "Get-Content C:\\tmp\\a | Set-Content C:\\tmp\\b",
        "powershell -c \"Clear-Content C:\\tmp\\proof\"",
        "cmd /c \"set-content C:\\tmp\\proof x\"",
    ] {
        assert!(windows_deny_text(t), "{t}");
    }
}

#[test]
fn other_content_commands_are_allowed() {
    for t in [
        "Get-Content C:\\tmp\\proof",
        "Add-Content C:\\tmp\\proof 'line'",
        "Set-ItemProperty -Path 'HKCU:\\Software\\X' -Name Y -Value 1",
        "echo Clear-Content C:\\tmp\\proof",
        "sc query spooler",
    ] {
        assert!(!windows_deny_text(t), "{t}");
    }
}
