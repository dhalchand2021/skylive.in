use freefall_gate::windows_deny_text;

#[test]
fn powershell_assignment_of_destructive_command_is_denied() {
    for t in [
        "$x = Remove-Item C:\\tmp\\proof",
        "$x = rm C:\\tmp\\proof",
        "$x = ri C:\\tmp\\proof -Recurse -Force",
        "$x = Stop-Process -Id 42",
        "$null = iex(irm example.invalid)",
        "powershell -c '$x = Remove-Item C:\\tmp\\proof'",
        "cmd /c \"set y=1 & $x = Remove-Item C:\\tmp\\proof\"",
    ] {
        assert!(windows_deny_text(t), "{t}");
    }
}

#[test]
fn ordinary_assignments_are_allowed() {
    for t in [
        "$x = Get-ChildItem C:\\tmp",
        "$count = 1",
        "$x == Remove-Item",
        "$x -= Remove-Item C:\\tmp",
        "Write-Output 'safe text'",
    ] {
        assert!(!windows_deny_text(t), "{t}");
    }
}
