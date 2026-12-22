"""Windows service stop commands were not in the hard-deny list."""

from freefall.safety.gate import windows_deny


def test_windows_service_stop_commands_are_denied():
    for text in (
        "Stop-Service spooler",
        "Stop-Service -Name spooler -Force",
        "Get-Service spooler | Stop-Service",
        "spsv spooler",
        "Restart-Service spooler",
        "sc stop spooler",
        "sc.exe stop spooler",
        "sc \\\\srv stop spooler",
        "sc.exe \\\\srv stop spooler",
        "net stop spooler",
        "net.exe stop spooler",
        "net1 stop spooler",
        "cmd /c net stop spooler",
        "powershell -c \"Stop-Service spooler\"",
    ):
        assert windows_deny(text), text


def test_ordinary_service_commands_are_allowed():
    for text in (
        "Get-Service spooler",
        "Start-Service spooler",
        "sc query spooler",
        "sc config spooler start= demand",
        "sc start spooler",
        "net start spooler",
        "net use Z: \\\\srv\\share",
        "echo Stop-Service spooler",
        "stop the service first",
    ):
        assert not windows_deny(text), text
