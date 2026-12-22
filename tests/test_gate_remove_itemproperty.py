"""PowerShell Remove-ItemProperty deletes registry values and aliases rp."""

from freefall.safety.gate import windows_deny


def test_powershell_remove_itemproperty_is_denied():
    for text in (
        "Remove-ItemProperty -Path 'HKCU:\\Software\\X' -Name Y",
        "Remove-ItemProperty HKCU:\\Software\\X -Name Y",
        "rp -Path 'HKCU:\\Software\\X' -Name Y",
        "Get-Item HKCU:\\Software\\X | Remove-ItemProperty -Name Y",
        "powershell -c \"Remove-ItemProperty HKCU:\\Software\\X -Name Y\"",
        "cmd /c rp HKCU:\\Software\\X -Name Y",
    ):
        assert windows_deny(text), text


def test_other_registry_property_commands_are_allowed():
    for text in (
        "Get-ItemProperty -Path 'HKCU:\\Software\\X' -Name Y",
        "Set-ItemProperty -Path 'HKCU:\\Software\\X' -Name Y -Value 1",
        "New-ItemProperty -Path 'HKCU:\\Software\\X' -Name Y -Value 1",
        "echo Remove-ItemProperty",
    ):
        assert not windows_deny(text), text
