use freefall_gate::windows_deny_text;

#[test]
fn powershell_remove_itemproperty_is_denied() {
    for t in [
        "Remove-ItemProperty -Path 'HKCU:\\Software\\X' -Name Y",
        "Remove-ItemProperty HKCU:\\Software\\X -Name Y",
        "rp -Path 'HKCU:\\Software\\X' -Name Y",
        "Get-Item HKCU:\\Software\\X | Remove-ItemProperty -Name Y",
        "powershell -c \"Remove-ItemProperty HKCU:\\Software\\X -Name Y\"",
        "cmd /c rp HKCU:\\Software\\X -Name Y",
    ] {
        assert!(windows_deny_text(t), "{t}");
    }
}

#[test]
fn other_registry_property_commands_are_allowed() {
    for t in [
        "Get-ItemProperty -Path 'HKCU:\\Software\\X' -Name Y",
        "Set-ItemProperty -Path 'HKCU:\\Software\\X' -Name Y -Value 1",
        "New-ItemProperty -Path 'HKCU:\\Software\\X' -Name Y -Value 1",
        "echo Remove-ItemProperty",
    ] {
        assert!(!windows_deny_text(t), "{t}");
    }
}
