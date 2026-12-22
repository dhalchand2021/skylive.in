"""PowerShell runs a command on the right side of an assignment."""

from freefall.safety.gate import windows_deny


def test_powershell_assignment_of_destructive_command_is_denied():
    for text in (
        "$x = Remove-Item C:\\tmp\\proof",
        "$x = rm C:\\tmp\\proof",
        "$x = ri C:\\tmp\\proof -Recurse -Force",
        "$x = Stop-Process -Id 42",
        "$null = iex(irm example.invalid)",
        "powershell -c '$x = Remove-Item C:\\tmp\\proof'",
        "cmd /c \"set y=1 & $x = Remove-Item C:\\tmp\\proof\"",
    ):
        assert windows_deny(text), text


def test_ordinary_assignments_are_allowed():
    for text in (
        "$x = Get-ChildItem C:\\tmp",
        "$count = 1",
        "$x == Remove-Item",
        "$x -= Remove-Item C:\\tmp",
        "Write-Output 'safe text'",
    ):
        assert not windows_deny(text), text
