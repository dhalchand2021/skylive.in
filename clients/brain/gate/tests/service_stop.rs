use freefall_gate::windows_deny_text;

#[test]
fn windows_service_stop_commands_are_denied() {
    for t in [
        "Stop-Service spooler",
        "Stop-Service -Name spooler -Force",
        "Get-Service spooler | Stop-Service",
        "spsv spooler",
        "Restart-Service spooler",
        "sc stop spooler",
        "sc.exe stop spooler",
        "sc \\\\srv stop spooler",
        "sc.exe \\\\srv stop spooler",
        "net stop spooler",
        "net.exe stop spooler",
        "net1 stop spooler",
        "cmd /c net stop spooler",
        "powershell -c \"Stop-Service spooler\"",
    ] {
        assert!(windows_deny_text(t), "{t}");
    }
}

#[test]
fn ordinary_service_commands_are_allowed() {
    for t in [
        "Get-Service spooler",
        "Start-Service spooler",
        "sc query spooler",
        "sc config spooler start= demand",
        "sc start spooler",
        "net start spooler",
        "net use Z: \\\\srv\\share",
        "echo Stop-Service spooler",
        "stop the service first",
    ] {
        assert!(!windows_deny_text(t), "{t}");
    }
}
