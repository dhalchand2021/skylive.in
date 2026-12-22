use freefall_gate::windows_deny_text;

#[test]
fn icacls_permission_changes_are_denied() {
    for t in [
        "icacls dir /deny everyone:(F)",
        "icacls C:\\Windows /reset /t",
        "icacls x /remove everyone",
        "icacls x /grant everyone:F",
        "icacls x /grant:r everyone:F",
        "icacls x /inheritance:r",
        "icacls x /setowner user",
        "icacls x /restore aclfile.txt",
        "icacls x /setintegritylevel low",
        "icacls.exe C:\\data /reset /t /c",
        "cmd /c icacls x /deny everyone:F",
        "powershell -c \"icacls x /deny everyone:F\"",
    ] {
        assert!(windows_deny_text(t), "{t}");
    }
}

#[test]
fn icacls_queries_and_other_commands_are_allowed() {
    for t in [
        "icacls C:\\folder",
        "icacls x /save acl.txt",
        "echo icacls x /deny everyone:F",
        "Get-Acl C:\\folder",
        "takeown /f C:\\folder /r",
    ] {
        assert!(!windows_deny_text(t), "{t}");
    }
}
