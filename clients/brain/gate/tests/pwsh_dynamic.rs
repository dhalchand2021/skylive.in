//! PowerShell dynamic invocation bypasses the Windows hard-deny rule.

use freefall_gate::windows_deny_text;

#[test]
fn dynamic_powershell_invocation_is_denied() {
    for t in [
        r#"pwsh -Command "& (Get-Command Remove-Item) C:\x""#,
        r#"pwsh -Command "& (gcm Remove-Item) C:\x""#,
        r#"pwsh -Command "& (Get-Command -Name Remove-Item) C:\x""#,
        r#"pwsh -Command "& ('Remove-'+'Item') C:\x""#,
        r#"pwsh -Command "$c = 'Remove-' + 'Item'; & $c C:\x""#,
        r"&(Get-Command Remove-Item) C:\x",
        r#"pwsh -Command "& $env:ComSpec /c del C:\x""#,
    ] {
        assert!(windows_deny_text(t), "{t}");
    }
}

#[test]
fn static_powershell_commands_stay_allowed() {
    for t in [
        r#"pwsh -Command "Get-Command Remove-Item""#,
        r#"pwsh -Command "Write-Output hello""#,
        r#"pwsh -Command "& { Write-Output hello }""#,
        "echo A & B",
    ] {
        assert!(!windows_deny_text(t), "{t}");
    }
    assert!(windows_deny_text(r#"pwsh -Command "& 'Remove-Item' C:\x""#));
}
