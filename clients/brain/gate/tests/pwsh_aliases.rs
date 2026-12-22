//! PowerShell aliases for Stop-Process bypass the Windows hard-deny rule.

use freefall_gate::windows_deny_text;

#[test]
fn stop_process_aliases_are_denied() {
    for t in [
        r#"pwsh -Command "spps -Id 1""#,
        r#"pwsh -Command "kill -Id 1""#,
        r#"powershell -Command "kill 1""#,
        r#"pwsh -Command "kill -Name notepad""#,
        "spps -Id 1",
        "kill -Id 1",
    ] {
        assert!(windows_deny_text(t), "{t}");
    }
}

#[test]
fn stop_process_alias_words_in_ordinary_text_stay_allowed() {
    for t in [
        "kill the process",
        r#"pwsh -Command "Write-Output kill""#,
        r#"pwsh -Command "Get-Process notepad""#,
    ] {
        assert!(!windows_deny_text(t), "{t}");
    }
    assert!(windows_deny_text(r#"pwsh -Command "Stop-Process -Id 1""#));
}
