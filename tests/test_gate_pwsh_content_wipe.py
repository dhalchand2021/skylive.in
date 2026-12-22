"""PowerShell content cmdlets can erase or overwrite file data."""

from freefall.safety.gate import windows_deny


def test_powershell_content_wipe_is_denied():
    for text in (
        "Clear-Content C:\\tmp\\proof",
        "Clear-Content -Path C:\\tmp\\proof -Force",
        "clc C:\\tmp\\proof",
        "Clear-Item C:\\tmp\\proof",
        "cli C:\\tmp\\proof",
        "Set-Content C:\\tmp\\proof ''",
        "Get-Content C:\\tmp\\a | Set-Content C:\\tmp\\b",
        "powershell -c \"Clear-Content C:\\tmp\\proof\"",
        "cmd /c \"set-content C:\\tmp\\proof x\"",
    ):
        assert windows_deny(text), text


def test_other_content_commands_are_allowed():
    for text in (
        "Get-Content C:\\tmp\\proof",
        "Add-Content C:\\tmp\\proof 'line'",
        "Set-ItemProperty -Path 'HKCU:\\Software\\X' -Name Y -Value 1",
        "echo Clear-Content C:\\tmp\\proof",
        "sc query spooler",
    ):
        assert not windows_deny(text), text
