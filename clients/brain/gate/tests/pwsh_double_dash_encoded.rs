//! pwsh reads its switches after a run of dashes too: `pwsh --enc <base64>`
//! runs an encoded script and `pwsh --Command Remove-Item x` runs the command.
//! The Windows gate must deny both, like the single-dash spellings in `deny.rs`.

use freefall_gate::windows_deny_text;

#[test]
fn pwsh_encoded_command_after_double_dashes_is_denied() {
    for t in [
        "pwsh --enc SQBFAFgA",
        "pwsh -NoProfile --encodedcommand SQBFAFgA",
        "pwsh --NoProfile --enc SQBFAFgA",
        "powershell --ec SQBFAFgA",
    ] {
        assert!(windows_deny_text(t), "{t}");
    }
}

#[test]
fn pwsh_command_after_double_dashes_is_denied() {
    for t in [
        r"pwsh --Command Remove-Item -Recurse C:\x",
        r"pwsh --NoProfile --Command del C:\x",
        r"pwsh --ExecutionPolicy Bypass --Command del C:\x",
        r"powershell --Command format C:",
        "pwsh --Command Stop-Computer",
    ] {
        assert!(windows_deny_text(t), "{t}");
    }
}

#[test]
fn double_dash_switches_that_are_not_encoded_stay_allowed() {
    for t in [
        "pwsh --Version",
        "pwsh -NoProfile --Command Get-Content x.txt -Encoding utf8",
        "pwsh --NoProfile --Command Get-Content x.txt -Encoding utf8",
        "pwsh --Command Write-Output hello",
    ] {
        assert!(!windows_deny_text(t), "{t}");
    }
}
