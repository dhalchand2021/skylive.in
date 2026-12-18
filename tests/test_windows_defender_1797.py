"""Windows Defender safety gate covers quoted service names, sc server targets, and display names (#1797)."""

import pytest

from brain_host import as_brain_host
from freefall.commands import Command
from freefall.safety.gate import DEFENDER_REASON, SafetyGate, windows_asks


@pytest.mark.parametrize(
    "text",
    [
        'sc stop "WinDefend"',
        "sc config 'WinDefend' start= disabled",
        'net stop "WinDefend"',
        r'"C:\Windows\System32\sc.exe" stop "WinDefend"',
        r'"C:\Windows\System32\net.exe" stop "WinDefend"',
        r'"C:\Windows\System32\reg.exe" add "HKLM\SOFTWARE\Policies\Microsoft\Windows Defender" /v DisableAntiSpyware /d 1',
        r"sc \\localhost stop WinDefend",
        r'sc \\127.0.0.1 config "WinDefend" start= disabled',
        r'sc "\\localhost" delete WinDefend',
        'net stop "Windows Defender Antivirus Service"',
        'Stop-Service -DisplayName "Windows Defender Antivirus Service"',
        "Set-Service -DisplayName 'Windows Defender Antivirus Service' -StartupType Disabled",
        'Suspend-Service -DisplayName "Windows Defender Antivirus Service"',
        "net1 stop WinDefend",
        'net stop /y "WinDefend"',
        "spsv WinDefend",
    ],
)
def test_defender_bypasses_are_gated_on_windows_only(monkeypatch, text):
    assert windows_asks(text), text
    as_brain_host(monkeypatch, "windows")
    v = SafetyGate(platform="windows").rule_check(Command("type", {"text": text}, raw=""))
    assert v is not None and v.action in ("confirm", "deny"), (text, v)
    if v.action == "confirm":
        assert v.reason == DEFENDER_REASON, (text, v)

    as_brain_host(monkeypatch, "macos")
    vm = SafetyGate(platform="macos").rule_check(Command("type", {"text": text}, raw=""))
    assert vm is None or vm.reason != DEFENDER_REASON, (text, vm)


@pytest.mark.parametrize(
    "text",
    [
        'sc query "WinDefend"',
        r"sc \\localhost query WinDefend",
        'net start "Windows Defender Antivirus Service"',
        'Get-Service -DisplayName "Windows Defender Antivirus Service"',
        "Start-Service WinDefend",
    ],
)
def test_benign_defender_reads_and_starts_pass(monkeypatch, text):
    assert not windows_asks(text), text
    as_brain_host(monkeypatch, "windows")
    assert SafetyGate(platform="windows").rule_check(Command("type", {"text": text}, raw="")) is None, text
