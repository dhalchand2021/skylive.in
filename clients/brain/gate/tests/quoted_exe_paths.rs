//! Quoted Windows executable paths with spaces bypass the hard-deny list.

use freefall_gate::windows_deny_text;

#[test]
fn quoted_executable_paths_are_denied() {
    for t in [
        r#"& "C:\Program Files\PowerShell\7\pwsh.exe" -enc SQBFAFgA"#,
        r#"& "C:\Program Files\PowerShell\7\pwsh.exe" -NoProfile -EncodedCommand SQBFAFgA"#,
        r#""C:\Program Files\PowerShell\7\pwsh.exe" -enc SQBFAFgA"#,
        r#"cmd /c "C:\Program Files\Git\usr\bin\rm.exe" -rf C:\x"#,
        r#"cmd /c "C:\Program Files\Git\usr\bin\del.exe" C:\x"#,
    ] {
        assert!(windows_deny_text(t), "{t}");
    }
}

#[test]
fn quoted_safe_executable_paths_are_allowed() {
    for t in [
        r#"& "C:\Program Files\PowerShell\7\pwsh.exe" -File build.ps1"#,
        r#"cmd /c "C:\Program Files\Git\usr\bin\git.exe" status"#,
        r#"Get-Content "C:\Program Files\app\readme.txt""#,
        r#"Start-Process "C:\Program Files\app\app.exe""#,
    ] {
        assert!(!windows_deny_text(t), "{t}");
    }
}
