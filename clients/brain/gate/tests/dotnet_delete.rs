//! PowerShell .NET delete APIs bypass the Windows hard-deny list.

use freefall_gate::windows_deny_text;

#[test]
fn dotnet_delete_apis_are_denied() {
    for t in [
        r"[System.IO.File]::Delete('C:\x\a.txt')",
        r"[System.IO.Directory]::Delete('C:\x', $true)",
        r"powershell [System.IO.File]::Delete('C:\x\a.txt')",
        r"Get-ChildItem C:\x; [System.IO.File]::Delete('C:\x\a.txt')",
        r"[IO.File]::Delete('C:\x\a.txt')",
        r#"[System.IO.File]::Delete("C:\x\a.txt")"#,
    ] {
        assert!(windows_deny_text(t), "{t}");
    }
}

#[test]
fn dotnet_safe_code_is_allowed() {
    for t in [
        r"[System.IO.File]::ReadAllText('C:\x\a.txt')",
        r"[System.IO.Directory]::CreateDirectory('C:\x')",
        r"Get-Content C:\x\a.txt",
        "git status",
    ] {
        assert!(!windows_deny_text(t), "{t}");
    }
}
